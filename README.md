# RCS Online-Bestellsystem (Mensa/Kita) — Home Assistant integration

A custom Home Assistant integration for the **RCS-OBS "Online-Bestellsystem"**
daycare/school meal-ordering platform by *RCS Richter Computer Systemhaus GmbH*
(`rcs.de` / `mms-rcs.de`) and its whitelabels (e.g. *Küchenkönige* by E&A
Gastronomie GmbH).

It reads, **per child account**, the **credit balance**, **booked dates** and
**bookable dates**, and surfaces them as sensors, a binary sensor, and a
calendar so you can automate booking reminders. The integration is
**read-only** — it never places or cancels orders.

`domain: rcs_obs` · `iot_class: cloud_polling` · one config entry per child.

## Features

- **Sensors** — credit balance (€, monetary), next booked meal (date + dish),
  meals booked this week, and a count of bookable-but-unbooked days.
- **Binary sensor** — *Booking needed*: on when there is at least one bookable,
  not-yet-booked, non-dismissed day. This is the primary automation hook.
- **Calendar** — each day is classified as **booked**, **bookable (not yet
  booked)**, **dismissed**, or **no booking possible**.
- **Services** — `rcs_obs.dismiss_day` / `rcs_obs.restore_day` toggle a local
  "won't attend" flag so a day stops (or resumes) triggering reminders. This is
  local Home Assistant state only; nothing is sent back to RCS-OBS.
- **Diagnostics** — tenant, facility/group, balance and a redacted per-day view.

## How it works

The backend is a shared multi-tenant JSON-RPC service at
`https://proxy.mms-rcs.de`; the caterer is selected by a `mandantId`. Auth is a
short-lived (15-minute) JWT obtained per poll cycle, so the integration logs in
fresh at the start of each cycle and re-logs in once on token expiry.

Polling runs **once per day at a random time in a night window (01:00–05:00)**
via a self-rescheduling `DataUpdateCoordinator` — meal data only changes around
daily ordering deadlines, so nightly is sufficient and gentle on the shared
backend. A manual refresh is available via the standard
`homeassistant.update_entity` action.

## Setup

The config flow asks how to identify the caterer:

1. **Discover from portal URL** — enter your caterer's ordering portal address;
   the tenant id and API endpoint are read from
   `<portal>/assets/enviroment.config.json` automatically.
2. **Enter tenant id manually** — fallback if discovery fails.

Then enter the **customer number** (Kundennummer) and **password** used on the
portal, plus an optional display name. One config entry is created per child;
add the integration again for each additional child.

## Detecting days you forgot to book

A day is "actionable" when a menu is offered, the order deadline has not passed
(`now < bestellschluss`), nothing is booked, and you have not dismissed it.
Three things surface these days:

- **`binary_sensor.<name>_booking_needed`** — `on` while any actionable day
  exists. Attributes: `count`, `dates` (list of `YYYY-MM-DD`), and
  `next_deadline` (ISO datetime of the soonest order cut-off).
- **`sensor.<name>_bookable_unbooked_days`** — the count, with a `dates`
  attribute.
- The **calendar** shows each such day as *"Buchbar – noch nicht gebucht"*.

A day drops off the list automatically once you book it, once its deadline
passes, or when you call `rcs_obs.dismiss_day` (e.g. the child won't attend).

### Daily reminder automation

Runs every day at 17:00 and, for **each** configured child, sends a notification
if that child's next order deadline falls within the next 14 days. The message
includes the child's name, how many days until the deadline (and the exact
date/time), and the still-unbooked dates. It loops over all children, so it
needs no edits when you add another one. Replace `notify.notify` with your
notifier (e.g. `notify.mobile_app_pixel`).

```yaml
automation:
  - alias: "RCS-OBS: Buchungserinnerung (Bestellschluss in 14 Tagen)"
    triggers:
      - trigger: time
        at: "17:00:00"
    actions:
      - repeat:
          for_each: >-
            {{ integration_entities('rcs_obs')
               | select('match', 'binary_sensor\..*_booking_needed$') | list }}
          sequence:
            - variables:
                eid: "{{ repeat.item }}"
                deadline: "{{ state_attr(eid, 'next_deadline') }}"
            - if:
                - condition: template
                  value_template: >-
                    {{ is_state(eid, 'on')
                       and deadline not in [none, 'unknown', 'unavailable']
                       and (as_datetime(deadline) - now()).total_seconds() <= 14 * 86400 }}
              then:
                - variables:
                    child: >-
                      {{ device_attr(device_id(eid), 'name_by_user')
                         or device_attr(device_id(eid), 'name') }}
                - action: notify.notify
                  data:
                    title: "Essen buchen für {{ child }}"
                    message: >-
                      {% set ns = namespace(d=[]) %}
                      {%- for x in (state_attr(eid, 'dates') or []) -%}
                        {% set ns.d = ns.d + [strptime(x, '%Y-%m-%d').strftime('%d.%m.')] %}
                      {%- endfor -%}
                      {{ child }}: Bestellschluss in
                      {{ (as_datetime(deadline).date() - now().date()).days }} Tag(en)
                      ({{ as_timestamp(deadline) | timestamp_custom('%d.%m. %H:%M') }}).
                      Noch nicht gebucht: {{ ns.d | join(', ') }}
```

### Querying a child's next deadline on demand

The `rcs_obs.get_next_deadline` action returns the next deadline (and the
still-bookable dates) for the targeted child — handy in scripts, templates, or
the *Developer Tools → Actions* page. Example response:

```yaml
children:
  - name: Clara
    next_deadline: "2026-07-03T08:00:00+02:00"
    in_days: 10
    dates: ["2026-06-28", "2026-06-29"]
```

## Installation

### HACS (custom repository)

Add this repository as a custom repository (type: *Integration*) in HACS,
install it, and restart Home Assistant. Then add the integration from
**Settings → Devices & Services → Add Integration → RCS Online-Bestellsystem**.

### Manual

Copy `custom_components/rcs_obs` into your Home Assistant `config/custom_components/`
directory and restart.

## Development

This repo is structured so the integration can be symlinked into a
`homeassistant-core` checkout for live testing:

```bash
ln -sfn "$(pwd)/custom_components/rcs_obs" \
  /path/to/homeassistant-core/config/custom_components/rcs_obs
```

Lint/format and validate with the core tooling:

```bash
ruff check custom_components/rcs_obs
ruff format --check custom_components/rcs_obs
python -m script.hassfest --integration-path config/custom_components/rcs_obs
```

## Scope

Read-only. Placing/cancelling orders is out of scope, as is the single-parent
*Sammelbesteller* (multiple children under one login) flow — though the API
client leaves the `bestellerId[n]` seam in place for a future addition.
