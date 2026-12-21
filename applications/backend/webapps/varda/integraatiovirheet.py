"""Payload-free parsing helpers for integration error reporting."""

import json
import re

from datetime import timedelta

HTTP_STATUS_KUVAUKSET = {
    400: "Virheellinen pyyntö",
    401: "Tunnistautuminen puuttuu tai on virheellinen",
    403: "Ei käyttöoikeutta",
    404: "Kohdetta ei löytynyt",
    405: "Pyyntömetodi ei ole sallittu",
    409: "Pyyntö on ristiriidassa kohteen nykyisen tilan kanssa",
    413: "Pyyntö on liian suuri",
    415: "Sisältötyyppiä ei tueta",
    429: "Liian monta pyyntöä",
    500: "Palvelinvirhe",
    502: "Virheellinen vastaus taustapalvelulta",
    503: "Palvelu ei ole käytettävissä",
    504: "Taustapalvelun aikakatkaisu",
}


def get_http_status_kuvaus(response_code):
    """Return a Finnish, payload-independent description for an HTTP status."""
    if response_code in HTTP_STATUS_KUVAUKSET:
        return HTTP_STATUS_KUVAUKSET[response_code]
    if 400 <= response_code <= 499:
        return f"Pyyntövirhe (HTTP {response_code})"
    if 500 <= response_code <= 599:
        return f"Palvelinvirhe (HTTP {response_code})"
    return f"Tuntematon virhe (HTTP {response_code})"


LIST_INDEX_PATTERN = re.compile(r"[0-9]+")
TRANSPARENT_KEYS = {"errors", "detail", "non_field_errors"}
MAX_DEPTH = 32


def _render_path(path):
    rendered = ""
    for segment in path:
        if segment == "[]":
            rendered += "[]"
        elif rendered:
            rendered += "." + segment
        else:
            rendered = segment
    return rendered or None


def _add_group(found, error_code, path):
    field = _render_path(path)
    found.add((error_code[:50], field[:200] if field is not None else None))


def _get_error_code(value):
    error_code = value.get("error_code")
    return error_code if isinstance(error_code, str) and error_code else None


def _child_path(path, key):
    if isinstance(key, str) and LIST_INDEX_PATTERN.fullmatch(key):
        return path + ["[]"]
    if key in TRANSPARENT_KEYS:
        return path
    return path + [str(key)]


def _walk_dict(found, value, path, depth, fallback_code):
    error_code = _get_error_code(value)
    if error_code:
        _add_group(found, error_code, path)
        return
    for key, child in value.items():
        _walk(found, child, _child_path(path, key), depth + 1, fallback_code)


def _walk_list(found, value, path, depth, fallback_code):
    for item in value:
        if not isinstance(item, dict):
            _add_group(found, fallback_code, path)
        elif _get_error_code(item):
            _add_group(found, _get_error_code(item), path)
        else:
            _walk(found, item, path + ["[]"], depth + 1, fallback_code)


def _walk(found, value, path, depth, fallback_code):
    if depth > MAX_DEPTH:
        _add_group(found, fallback_code, path)
    elif isinstance(value, dict):
        _walk_dict(found, value, path, depth, fallback_code)
    elif isinstance(value, list):
        _walk_list(found, value, path, depth, fallback_code)
    else:
        _add_group(found, fallback_code, path)


def _decode_json_object(response_body):
    if not isinstance(response_body, str) or not response_body.strip():
        return None
    try:
        decoded = json.loads(response_body)
    except (ValueError, TypeError):
        return None
    return decoded if isinstance(decoded, dict) else None


def parse_virheryhmat(response_body, response_code):
    """Extract distinct error codes and normalized field paths from a JSON body."""
    fallback_code = f"HTTP {response_code}"
    decoded = _decode_json_object(response_body)
    found = set()
    if decoded is not None:
        _walk(found, decoded, [], 0, fallback_code)
    if not found:
        return [(fallback_code, None)]
    return sorted(found, key=lambda group: (group[0], group[1] or ""))


def aggregate_virheryhmat(rows):
    """Fold failed request rows into deterministic, payload-free error groups."""
    groups = {}
    for row in rows:
        response_code = row["response_code"]
        endpoint = row["request_url_simple"][:200]
        timestamp = row["timestamp"]
        for error_code, kentta in parse_virheryhmat(row["response_body"], response_code):
            key = (
                row["vakajarjestaja_id"],
                row["request_method"],
                endpoint,
                error_code,
                kentta,
            )
            group = groups.get(key)
            if group is None:
                groups[key] = {
                    "vakajarjestaja_id": key[0],
                    "request_method": key[1],
                    "request_url_simple": key[2],
                    "error_code": key[3],
                    "kentta": key[4],
                    "response_code": response_code,
                    "count": 1,
                    "first_timestamp": timestamp,
                    "last_timestamp": timestamp,
                }
            else:
                group["count"] += 1
                group["response_code"] = max(group["response_code"], response_code)
                group["first_timestamp"] = min(group["first_timestamp"], timestamp)
                group["last_timestamp"] = max(group["last_timestamp"], timestamp)

    return sorted(
        groups.values(),
        key=lambda group: (
            group["vakajarjestaja_id"],
            group["request_method"],
            group["request_url_simple"],
            group["error_code"],
            group["kentta"] or "",
        ),
    )


# Request log is kept for 90 days, so a longer range would only add work
MAX_AIKAVALI_DAYS = 90


class AikavaliLiianPitka(ValueError):
    pass


def resolve_aikavali(today, summary_date_after, summary_date_before):
    """
    Default to today and the previous 29 days. Raise ValueError if the range is inverted and AikavaliLiianPitka
    if it is longer than MAX_AIKAVALI_DAYS days (both ends inclusive).
    """
    if summary_date_before is None:
        summary_date_before = today
    if summary_date_after is None:
        summary_date_after = summary_date_before - timedelta(days=29)
    if summary_date_after > summary_date_before:
        raise ValueError("summary_date_after must not be later than summary_date_before")
    if (summary_date_before - summary_date_after).days + 1 > MAX_AIKAVALI_DAYS:
        raise AikavaliLiianPitka(f"Date range must be at most {MAX_AIKAVALI_DAYS} days")
    return summary_date_after, summary_date_before


def valitse_top_virheet(rows, limit=5):
    """Return each organisation's ranked top errors with safe HTTP descriptions."""
    grouped = {}
    for row in rows:
        grouped.setdefault(row["vakajarjestaja_id"], []).append(row)

    result = {}
    for vakajarjestaja_id, org_rows in grouped.items():
        ranked = sorted(
            org_rows,
            key=lambda row: (
                -row["count"],
                -row["last_timestamp"].timestamp(),
                row["request_method"],
                row["request_url_simple"],
                row["error_code"],
                row["kentta"] or "",
            ),
        )
        result[vakajarjestaja_id] = [
            {
                **{key: value for key, value in row.items() if key != "vakajarjestaja_id"},
                "http_status_kuvaus": get_http_status_kuvaus(row["response_code"]),
            }
            for row in ranked[:limit]
        ]
    return result
