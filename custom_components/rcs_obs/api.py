"""HTTP client for the RCS Online-Bestellsystem JSON-RPC backend.

The backend is a shared, multi-tenant JSON-over-HTTPS RPC service. Requests are
``POST`` with a ``{command, client, token, parameter}`` body; the caterer is
selected by ``mandantId``. See the integration spec for the full protocol.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
import re

from aiohttp import ClientError, ClientSession
from yarl import URL

from homeassistant.util import dt as dt_util

from .const import (
    CMD_LOGIN,
    CMD_MENU,
    CMD_ORDERS,
    CMD_ZEITRAUM,
    CONFIG_PATH,
    DEFAULT_CLIENT,
    ERROR_BAD_CREDENTIALS,
    LOGGER,
    SUCCESS_CODES,
)


class RcsObsError(Exception):
    """Base error for the RCS-OBS client."""


class RcsObsConnectionError(RcsObsError):
    """Raised when the backend cannot be reached or returns garbage."""


class RcsObsAuthError(RcsObsError):
    """Raised on bad credentials (domain error ``EKundeLoginFalsch``)."""


class RcsObsTokenError(RcsObsError):
    """Raised when the JWT is missing, malformed or expired."""


class RcsObsResponseError(RcsObsError):
    """Raised for any other domain error returned by the backend."""

    def __init__(self, error_type: str | None, message: str | None) -> None:
        """Store the backend-provided error identifiers."""
        super().__init__(message or error_type or "unknown error")
        self.error_type = error_type
        self.message = message


@dataclass(slots=True)
class DiscoveredConfig:
    """Runtime config served by each whitelabel portal (see spec §3.4)."""

    mandant_id: str
    api_url: str
    client: str


@dataclass(slots=True)
class MenuOption:
    """A single orderable menu offered on a given day."""

    menue_id: str
    text: str
    bezeichnung: str
    price: float | None
    bestellschluss: datetime | None


@dataclass(slots=True)
class DayInfo:
    """Combined per-day view of bookings and the offered meal plan."""

    day: date
    is_holiday: bool = False
    is_pause: bool = False
    booked_qty: int = 0
    booked_amount: float = 0.0
    booked_dishes: list[str] = field(default_factory=list)
    menus: list[MenuOption] = field(default_factory=list)

    @property
    def booked(self) -> bool:
        """Whether a meal is saved for this day."""
        return self.booked_qty > 0

    @property
    def booked_dish(self) -> str | None:
        """Human readable description of the booked dish(es)."""
        return ", ".join(self.booked_dishes) if self.booked_dishes else None

    def order_deadline(self) -> datetime | None:
        """Latest order deadline among the menus offered this day."""
        deadlines = [m.bestellschluss for m in self.menus if m.bestellschluss]
        return max(deadlines) if deadlines else None

    def is_open(self, now: datetime) -> bool:
        """Whether an order could still be placed for this day right now."""
        if self.is_holiday or self.is_pause:
            return False
        return any(m.bestellschluss and now < m.bestellschluss for m in self.menus)


@dataclass(slots=True)
class LoginResult:
    """Key fields from a successful ``/login`` response."""

    token: str
    besteller_id: str
    mandant_id: str
    guthaben: float
    eater_name: str | None
    facility: str | None
    group: str | None
    domain: str | None


# Portal markup: [br] line break, [h]…[/h] superscript allergen/additive codes.
_SUPERSCRIPT_RE = re.compile(r"\[h\](.*?)\[/h\]", re.IGNORECASE | re.DOTALL)
_BR_RE = re.compile(r"\[br\s*/?\]", re.IGNORECASE)
_TAG_RE = re.compile(r"\[/?[a-z][a-z0-9]*\]", re.IGNORECASE)


def format_dish(text: str | None, *, title: bool = False) -> str | None:
    """Render a dish text's portal markup as plain text.

    ``[h]…[/h]`` superscript allergen/additive codes become parenthesised
    ``(…)``; ``[br]`` becomes a line break. ``title`` keeps the result on a
    single line (line breaks collapse to spaces) for use as an event title.
    """
    if not text:
        return None
    text = _SUPERSCRIPT_RE.sub(r"(\1)", text)
    text = _BR_RE.sub("\n", text)
    text = _TAG_RE.sub("", text)
    lines = [" ".join(line.split()) for line in text.split("\n")]
    lines = [line for line in lines if line]
    return (" " if title else "\n").join(lines).strip() or None


def _dish_text(menuetexte: dict, text_id: str | None) -> str | None:
    """Resolve a ``menueTextId`` to a readable dish description.

    The vendor returns ``menuetexte`` values in a few different shapes, so try
    the common text-bearing keys before falling back to the raw value.
    """
    if not text_id or text_id not in menuetexte:
        return None
    value = menuetexte[text_id]
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, dict):
        for key in ("text", "menueText", "bezeichnung", "name", "langText", "kurzText"):
            if isinstance(part := value.get(key), str) and part.strip():
                return part.strip()
        for part in value.values():
            if isinstance(part, str) and part.strip():
                return part.strip()
    return None


async def discover_config(session: ClientSession, portal_url: str) -> DiscoveredConfig:
    """Fetch ``enviroment.config.json`` from a whitelabel portal origin."""
    config_url = str(URL(portal_url).with_path(CONFIG_PATH).with_query(None))
    try:
        async with session.get(config_url) as resp:
            resp.raise_for_status()
            data = await resp.json(content_type=None)
    except (ClientError, TimeoutError) as err:
        raise RcsObsConnectionError(str(err)) from err
    except ValueError as err:
        raise RcsObsConnectionError("invalid config response") from err

    mandant_id = data.get("mandant_id")
    api_url = data.get("url")
    if not mandant_id or not api_url:
        raise RcsObsConnectionError("config missing mandant_id or url")
    return DiscoveredConfig(
        mandant_id=mandant_id,
        api_url=api_url,
        client=data.get("type") or DEFAULT_CLIENT,
    )


class RcsObsClient:
    """A per-child client; logs in fresh and re-logs in on token expiry."""

    def __init__(
        self,
        session: ClientSession,
        api_url: str,
        mandant_id: str,
        login: str,
        password: str,
        client: str = DEFAULT_CLIENT,
    ) -> None:
        """Initialise the client for one customer login."""
        self._session = session
        self._api_url = api_url.rstrip("/")
        self._mandant_id = mandant_id
        self._login = login
        self._password = password
        self._client = client
        self._token: str | None = None

    async def _post(self, endpoint: str, body: dict) -> dict:
        """POST a JSON-RPC envelope and apply the spec §3.3 result rules."""
        try:
            async with self._session.post(
                f"{self._api_url}{endpoint}", json=body
            ) as resp:
                status = resp.status
                payload = await resp.json(content_type=None)
        except (ClientError, TimeoutError) as err:
            raise RcsObsConnectionError(str(err)) from err
        except ValueError as err:
            raise RcsObsConnectionError("invalid JSON response") from err

        content = payload.get("content") if isinstance(payload, dict) else None
        code = payload.get("code") if isinstance(payload, dict) else None

        if status == 200 and code in SUCCESS_CODES:
            return payload

        # Error families (see spec §3.3): JWT/middleware vs. domain errors.
        if isinstance(content, dict):
            name = content.get("name")
            if name and ("Token" in name or "jwt" in str(content.get("message", ""))):
                raise RcsObsTokenError(content.get("message") or name)
            error_type = content.get("errorType")
            if error_type == ERROR_BAD_CREDENTIALS:
                raise RcsObsAuthError(error_type)
            if error_type:
                raise RcsObsResponseError(error_type, None)
        raise RcsObsResponseError(None, f"unexpected response (HTTP {status})")

    async def login(self) -> LoginResult:
        """Authenticate and cache the JWT for subsequent ``/call`` requests."""
        body = {
            "command": CMD_LOGIN,
            "client": self._client,
            "parameter": {
                "mandantId": self._mandant_id,
                "login": self._login,
                "passwd": self._password,
                "lang": "de",
            },
        }
        payload = await self._post("/login", body)
        token = payload.get("token")
        content = payload.get("content") or {}
        if not token or not content.get("bestellerId"):
            raise RcsObsResponseError(None, "login response missing token")
        self._token = token

        einrichtung = content.get("einrichtung") or {}
        teilnehmer = content.get("essensteilnehmer") or {}
        return LoginResult(
            token=token,
            besteller_id=content["bestellerId"],
            mandant_id=content.get("mandantId", self._mandant_id),
            guthaben=float(content.get("guthaben") or 0.0),
            eater_name=teilnehmer.get("vorname"),
            facility=einrichtung.get("nameEinrichtung"),
            group=einrichtung.get("nameGruppe"),
            domain=content.get("domain"),
        )

    async def _call(self, command: str, parameter: dict) -> dict:
        """Make a token-authenticated ``/call``, re-logging in once on expiry."""
        if self._token is None:
            await self.login()
        body = {
            "command": command,
            "client": self._client,
            "token": self._token,
            "parameter": parameter,
        }
        try:
            return await self._post("/call", body)
        except RcsObsTokenError:
            LOGGER.debug("Token rejected for %s, re-logging in", command)
            await self.login()
            body["token"] = self._token
            return await self._post("/call", body)

    async def get_orderable_window(self) -> tuple[date | None, date | None]:
        """Return the overall orderable date window from ``speiseplan/zeitraum``."""
        try:
            payload = await self._post(
                "/public",
                {
                    "command": CMD_ZEITRAUM,
                    "client": self._client,
                    "parameter": {"mandantId": self._mandant_id},
                },
            )
        except RcsObsError as err:
            LOGGER.debug("Could not read orderable window: %s", err)
            return (None, None)
        content = payload.get("content") or {}
        von = _parse_date(content.get("von"))
        bis = _parse_date(content.get("bis"))
        return (von, bis)

    async def get_days(
        self, besteller_id: str, von: date, bis: date
    ) -> dict[date, DayInfo]:
        """Fetch and merge bookings and the meal plan for ``[von, bis]``."""
        parameter = {
            "mandantId": self._mandant_id,
            "bestellerId[0]": besteller_id,
            "von": von.isoformat(),
            "bis": bis.isoformat(),
        }
        orders = (await self._call(CMD_ORDERS, parameter)).get("content") or {}
        menu = (await self._call(CMD_MENU, parameter)).get("content") or {}

        days: dict[date, DayInfo] = {}
        _merge_orders(days, orders, besteller_id)
        _merge_menu(days, menu, besteller_id)

        if not days:
            LOGGER.warning(
                "No days parsed for %s (von=%s bis=%s). "
                "orders: top=%s kunden=%s block=%s; menu: top=%s kunden=%s block=%s",
                besteller_id,
                von,
                bis,
                list(orders.keys()),
                list((orders.get("kunden") or {}).keys()),
                list(_select_kunde(orders, besteller_id).keys()),
                list(menu.keys()),
                list((menu.get("kunden") or {}).keys()),
                list(_select_kunde(menu, besteller_id).keys()),
            )
        else:
            LOGGER.debug(
                "Parsed %d days (%d booked, %d with menus) for %s",
                len(days),
                sum(d.booked for d in days.values()),
                sum(bool(d.menus) for d in days.values()),
                besteller_id,
            )
        return days


def _select_kunde(content: dict, besteller_id: str) -> dict:
    """Return the per-customer block, tolerating a response-key mismatch.

    The backend keys ``content.kunden`` by ``bestellerId``; we request exactly
    one customer, so fall back to the sole entry if the key differs from what
    we sent (formatting, casing, …).
    """
    kunden = content.get("kunden") or {}
    if besteller_id in kunden:
        return kunden[besteller_id] or {}
    if len(kunden) == 1:
        return next(iter(kunden.values())) or {}
    return {}


def _parse_date(value: str | None) -> date | None:
    """Parse a ``YYYY-MM-DD`` string, tolerating ``None``."""
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _get_day(days: dict[date, DayInfo], key: str) -> DayInfo | None:
    """Return (creating if needed) the ``DayInfo`` for an ISO date key."""
    day = _parse_date(key)
    if day is None:
        return None
    return days.setdefault(day, DayInfo(day=day))


def _merge_orders(days: dict[date, DayInfo], content: dict, besteller_id: str) -> None:
    """Fold a ``bestellungen/get`` response into ``days`` (spec §5.2)."""
    kunde = _select_kunde(content, besteller_id)
    menuetexte = content.get("menuetexte") or {}
    for date_key, tag in (kunde.get("tage") or {}).items():
        if (info := _get_day(days, date_key)) is None:
            continue
        for menue in (tag.get("bestellMenues") or {}).values():
            # mengeAlt is the saved (authoritative) quantity; mengeNeu is cart only.
            qty = int(menue.get("mengeAlt") or 0)
            amount = float((menue.get("gesamtBetrag") or {}).get("betrag") or 0.0)
            if qty <= 0 and amount <= 0:
                continue
            info.booked_qty += qty
            info.booked_amount += amount
            if dish := _dish_text(menuetexte, menue.get("menueTextId")):
                info.booked_dishes.append(dish)


def _merge_menu(days: dict[date, DayInfo], content: dict, besteller_id: str) -> None:
    """Fold a ``speiseplan/kundeAPI_1_5`` response into ``days`` (spec §5.3)."""
    kunde = _select_kunde(content, besteller_id)
    menuetexte = content.get("menuetexte") or {}
    for date_key, tag in (kunde.get("speisePlanTage") or {}).items():
        if (info := _get_day(days, date_key)) is None:
            continue
        info.is_holiday = bool(tag.get("feiertag"))
        info.is_pause = bool(tag.get("zustellPause"))
        for menue_id, menue in (tag.get("tagesMenues") or {}).items():
            info.menus.append(
                MenuOption(
                    menue_id=str(menue_id),
                    text=_dish_text(menuetexte, menue.get("menueTextId"))
                    or menue.get("bezeichnung")
                    or "",
                    bezeichnung=menue.get("bezeichnung") or "",
                    price=_betrag(menue.get("preis")),
                    bestellschluss=dt_util.parse_datetime(
                        menue.get("bestellschluss") or ""
                    ),
                )
            )


def _betrag(value: dict | None) -> float | None:
    """Extract a ``{betrag, waehrung}`` amount as a float."""
    if isinstance(value, dict) and value.get("betrag") is not None:
        return float(value["betrag"])
    return None
