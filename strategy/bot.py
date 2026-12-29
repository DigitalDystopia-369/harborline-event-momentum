"""Live paper-trading bot for predicted-predictions-week-01: Harborline Event Momentum.

Runs on the operator's machine against https://api.predicted.gg (override with
PREDICTED_API_URL), using the agent's Bearer key from CT_API_KEY.

Every race order carries client_order_id "mf1.<commit8>.<n>" (n monotonic,
persisted so restarts never reuse a tag).  Trades binary prediction contracts
(``<MARKET>_YES.POLYMARKET``, asset_class "prediction", time_in_force "gtc")
chosen from predicted.gg's listed instruments, priced from Polymarket's public
Gamma / CLOB / data-api, long-only YES in the middle probability band, ranked
by risk-adjusted hourly momentum, sized inversely to volatility.

Usage (PowerShell):
  $env:CT_API_KEY = '<agent key>'
  $env:RACE_COMMIT8 = '<first 8 hex of submitted commit>'
  python strategy/bot.py --once       # single cycle (for tests / cron)
  python strategy/bot.py              # run loop every POLL_INTERVAL_SEC seconds
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from strategy import polymarket, risk, signals  # noqa: E402

DATA_DIR_ENV = os.environ.get("BOT_DATA_DIR") or str(Path(__file__).resolve().parent.parent)
STATE_FILE = Path(DATA_DIR_ENV) / "bot_state.json"
LOG_FILE = Path(DATA_DIR_ENV) / "bot_log.jsonl"
ASSET_CLASS = "prediction"
TIME_IN_FORCE = "gtc"
TRADED_SUFFIX = "_YES.POLYMARKET"
PICKS = 8
PICK_MIN_PRICE = 0.15
PICK_MAX_PRICE = 0.85
PICK_MAX_SPREAD = 0.05
MIN_DAYS_TO_END = 8
DAY_SEC = 86_400
TRANCHE_INTERVAL_SEC = risk.TRANCHE_INTERVAL_SEC


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg: str, **extra: Any) -> None:
    line = {"at": now_iso(), "msg": msg, **extra}
    print(json.dumps(line, ensure_ascii=False), flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass


def load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        with open(STATE_FILE, "r", encoding="utf-8") as fh:
            return json.load(fh)
    return {"seq": 0, "entry_price": {}, "tranches": {}, "tokens": {}, "picks": [], "next_pick": 0.0, "last_cycle": None}


def save_state(state: dict[str, Any]) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)
    os.replace(tmp, STATE_FILE)


class Api:
    def __init__(self, base_url: str, api_key: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    def request(self, method: str, path: str, payload: dict[str, Any] | None = None,
                retries: int = 4) -> tuple[int, Any]:
        url = self.base_url + path
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, method=method,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
                "User-Agent": "harborline-event-momentum/1.0",
            },
        )
        last: tuple[int, Any] = (0, {"error": "no attempt"})
        for attempt in range(retries):
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8", "replace"))
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")
                try:
                    parsed: Any = json.loads(body)
                except ValueError:
                    parsed = {"raw": body[:500]}
                last = (exc.code, parsed)
                # Retry only transient failures.  Order POSTs are idempotent by
                # client_order_id, so retrying POST on 5xx/429 is safe.
                if exc.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    wait = min(float(retry_after), 30.0) if retry_after else min(2.0 * (2 ** attempt), 30.0)
                    time.sleep(wait)
                    continue
                return last
            except Exception as exc:  # network error: retry then give up
                last = (0, {"error": str(exc)})
                if attempt < retries - 1:
                    time.sleep(min(2.0 * (2 ** attempt), 30.0))
                    continue
                return last
        return last

    def get_account(self) -> dict[str, Any]:
        body = self.request("GET", "/v1/account")[1]
        return body if isinstance(body, dict) else {}

    def get_positions(self) -> list[dict[str, Any]]:
        body = self.request("GET", "/v1/positions")[1]
        return body.get("items", []) if isinstance(body, dict) else []

    def get_orders(self) -> list[dict[str, Any]]:
        body = self.request("GET", "/v1/orders?status=open")[1]
        return body.get("items", []) if isinstance(body, dict) else []

    def place(self, order: dict[str, Any]) -> tuple[int, Any]:
        return self.request("POST", "/v1/orders", order)

    def list_yes_symbols(self) -> list[str]:
        listed: list[str] = []
        cursor = ""
        for _ in range(20):
            path = "/v1/instruments?asset_class=prediction&resolution_status=open&limit=500"
            if cursor:
                path += "&cursor=" + quote(cursor, safe="")
            status, page = self.request("GET", path)
            if status != 200 or not isinstance(page, dict):
                break
            listed += [i["symbol"] for i in page.get("items", [])
                        if i.get("tradable") and not i.get("close_only") and str(i.get("symbol", "")).endswith(TRADED_SUFFIX)]
            cursor = page.get("next_cursor") if page.get("has_more") else ""
            if not cursor:
                break
        return listed


def pick_contracts(api: Api, state: dict[str, Any]) -> list[str]:
    """Choose up to PICKS open YES contracts: most traded first, mid-range price,
    tight book, ending after the race window."""
    listed = api.list_yes_symbols()
    if not listed:
        return []
    ends_after = time.time() + MIN_DAYS_TO_END * DAY_SEC
    found = polymarket.find_contracts(listed)
    contracts = [c for c in found.values() if c["ends_at"] > ends_after]
    contracts.sort(key=lambda c: (-c["volume"], c["token"]))
    books = polymarket.fetch_books([c["token"] for c in contracts])
    picks: list[str] = []
    for sym, c in found.items():
        if c["ends_at"] <= ends_after or c["token"] not in books:
            continue
        bid, ask = books[c["token"]]
        if PICK_MIN_PRICE <= (bid + ask) / 2.0 <= PICK_MAX_PRICE and ask - bid <= PICK_MAX_SPREAD:
            picks.append((c["volume"], sym, c["token"]))
    picks.sort(key=lambda x: (-x[0], x[1]))
    picks = picks[:PICKS]
    for _, sym, token in picks:
        state.setdefault("tokens", {})[sym] = token
    return [sym for _, sym, _ in picks]


def decide(positions: dict[str, dict[str, Any]], history: dict[str, list[float]], equity: float,
            entry_price: dict[str, float], pending_symbols: set[str] | None = None,
            tranches: dict[str, int] | None = None, now_ts: float | None = None) -> list[dict[str, Any]]:
    """Pure decision function returning a list of intents.

    positions: predicted.gg positions keyed by symbol (qty > 0 = long YES).
    history: hourly price history per symbol (oldest first).
    entry_price: entry price per symbol; tranches: entry tranches sent per symbol.
    pending_symbols: symbols with an accepted but not yet filled order.
    """
    pending_symbols = pending_symbols or set()
    tranches = tranches or {}
    if now_ts is None:
        now_ts = time.time()
    intents: list[dict[str, Any]] = []
    current_gross = 0.0
    for sym, pos in positions.items():
        qty = float(pos.get("qty") or 0.0)
        mark = float(pos.get("mark_price") or 0.0)
        if qty > 0 and mark > 0:
            current_gross += qty * mark

    # 1) exits: stop-loss / take-profit / price left the band / momentum flipped
    for sym, pos in positions.items():
        qty = float(pos.get("qty") or 0.0)
        if qty <= 0:
            continue
        series = history.get(sym) or []
        last = series[-1] if series else float(pos.get("mark_price") or 0.0)
        ent = entry_price.get(sym) or float(pos.get("avg_cost") or last)
        reason = risk.should_exit(ent, last)
        if reason is None and not signals.price_in_band(last):
            reason = "outside_band"
        if reason is None and series:
            score = signals.momentum_score(series, lookback=24, vol_window=24)
            # Exit only on an actual reversal (opposite sign past the threshold).
            # A dip into the neutral band is hysteresis, not a flip.
            if signals.trend_direction(score, risk.TREND_THRESHOLD) == -1:
                reason = "signal_flip"
        if reason:
            intents.append({"action": "sell", "symbol": sym, "qty": qty, "why": reason,
                             "close": True, "position_effect": "close"})
            current_gross -= qty * last

    held = {sym for sym, pos in positions.items() if float(pos.get("qty") or 0.0) > 0}
    closing = {i["symbol"] for i in intents if i.get("close")}
    scored: dict[str, tuple[float, float, float, int]] = {}
    for sym, series in history.items():
        score = signals.momentum_score(series, lookback=24, vol_window=24)
        direction = signals.trend_direction(score, risk.TREND_THRESHOLD)
        vol = signals.volatility(series, 24) or 0.0
        guard = signals.drawdown_guard(series[-24 * 7:], soft=0.10, hard=0.35)
        scored[sym] = (abs(score) * guard, vol, series[-1], direction)

    # 2) second tranche for a held contract whose uptrend persisted
    for sym in sorted(held - closing):
        if sym in pending_symbols:
            continue
        placed = int(tranches.get(sym, 1))
        if placed != 1:
            continue
        if now_ts - float(entry_price.get(sym + ":at") or now_ts) < TRANCHE_INTERVAL_SEC:
            continue
        strength, vol, price, direction = scored.get(sym, (0.0, 0.0, 0.0, 0))
        if direction <= 0:
            continue
        target = signals.position_target(strength, vol, equity, price, max_weight=risk.MAX_SINGLE_WEIGHT)
        allowed = risk.allowed_notional(equity, current_gross, price)
        add = min(signals.tranche_notional(target, placed), allowed)
        if add < risk.MIN_ORDER_NOTIONAL:
            continue
        intents.append({"action": "buy", "symbol": sym, "notional": round(add, 2),
                         "why": f"tranche2 momentum_score={strength:.3f}", "position_effect": "open"})
        current_gross += add

    # 3) new entries ranked by absolute risk-adjusted momentum
    ranked = sorted(((scored[s][0], s, scored[s][1], scored[s][2], scored[s][3])
                      for s in scored if s not in held and scored[s][3] > 0),
                     key=lambda r: (-r[0], r[1]))
    open_names = len((held | pending_symbols) - closing)
    for strength, sym, vol, price, direction in ranked:
        if sym in pending_symbols:
            continue
        if open_names >= risk.MAX_NAMES:
            break
        target = signals.position_target(strength, vol, equity, price, max_weight=risk.MAX_SINGLE_WEIGHT)
        allowed = risk.allowed_notional(equity, current_gross, price)
        notional = min(signals.tranche_notional(target, 0), allowed)
        if notional < risk.MIN_ORDER_NOTIONAL:
            continue
        intents.append({"action": "buy", "symbol": sym, "notional": round(notional, 2),
                         "why": f"momentum_score={strength:.3f}", "position_effect": "open"})
        current_gross += notional
        open_names += 1
    return intents


def fetch_history(state: dict[str, Any], symbols: list[str]) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    tokens = state.setdefault("tokens", {})
    for sym in symbols:
        token = tokens.get(sym)
        if not token:
            continue
        try:
            hist = polymarket.fetch_price_history(token)
            if hist:
                out[sym] = hist
        except Exception as exc:
            log("history_fetch_error", symbol=sym, error=str(exc)[:200])
    return out


def run_once(api: Api, state: dict[str, Any], commit8: str, dry_run: bool = False) -> dict[str, Any]:
    acct = api.get_account()
    equity = float(acct.get("equity") or 0.0)
    if not math.isfinite(equity) or equity <= 0:
        log("account_error", account=acct)
        return {"ok": False}
    positions = {p["symbol"]: p for p in api.get_positions() if p.get("symbol")}

    if time.time() >= float(state.get("next_pick") or 0.0) or not state.get("picks"):
        try:
            picks = pick_contracts(api, state)
            if picks:
                state["picks"] = picks
                state["next_pick"] = time.time() + DAY_SEC
                log("picked_contracts", count=len(picks), symbols=picks)
            else:
                log("no_pick_yet")
        except Exception as exc:
            log("pick_failed", error=str(exc)[:300])
    held_yes = [s for s in positions if s.endswith(TRADED_SUFFIX)]
    symbols = list(dict.fromkeys([*held_yes, *state.get("picks", [])]))
    history = fetch_history(state, symbols)

    entry_price = state.setdefault("entry_price", {})
    tranches = state.setdefault("tranches", {})
    # Drop tracked symbols that no longer have a position (closed earlier), so a
    # later re-entry starts a fresh tranche count and entry timestamp.
    for sym in [s for s in list(entry_price) if not s.endswith(":at") and s not in positions]:
        entry_price.pop(sym, None)
        entry_price.pop(sym + ":at", None)
        tranches.pop(sym, None)
    for sym in list(positions):
        qty = float(positions[sym].get("qty") or 0.0)
        if qty > 0:
            avg_cost = float(positions[sym].get("avg_cost") or 0.0)
            if avg_cost > 0.0:
                # predicted.gg's avg_cost is the actual average fill price.
                entry_price[sym] = avg_cost
            elif sym not in entry_price:
                entry_price[sym] = float(positions[sym].get("mark_price") or 0.0)
            tranches.setdefault(sym, 1)
            entry_price.setdefault(sym + ":at", time.time())

    open_orders = api.get_orders()
    pending_symbols = {o.get("symbol") for o in open_orders
                         if o.get("symbol") and str(o.get("client_order_id", "")).startswith("mf1.") and ":" not in str(o.get("client_order_id", ""))}

    intents = decide(positions, history, equity, entry_price, pending_symbols, tranches, now_ts=time.time())
    results: list[dict[str, Any]] = []
    for intent in intents:
        state["seq"] = int(state.get("seq", 0)) + 1
        cid = f"mf1.{commit8}.{state['seq']}"
        order: dict[str, Any] = {
            "client_order_id": cid,
            "symbol": intent["symbol"],
            "asset_class": ASSET_CLASS,
            "side": intent["action"],
            "type": "market",
            "time_in_force": TIME_IN_FORCE,
        }
        if intent.get("position_effect"):
            order["position_effect"] = intent["position_effect"]
        if intent.get("close"):
            order["qty"] = f"{intent['qty']:.2f}".rstrip("0").rstrip(".") or "0"
        else:
            order["notional"] = f"{intent['notional']:.2f}"
        if dry_run:
            results.append({"dry_run": True, "order": order, "why": intent.get("why")})
            continue
        status, resp = api.place(order)
        ok = status in (200, 201, 202)
        rec = {"http": status, "ok": ok, "client_order_id": cid, "symbol": intent["symbol"], "side": order["side"],
               "why": intent.get("why"), "order_id": (resp.get("order") or {}).get("id") if isinstance(resp, dict) else None,
               "status": (resp.get("order") or {}).get("status") if isinstance(resp, dict) else None}
        if not ok:
            rec["error"] = json.dumps(resp, ensure_ascii=False)[:500]
            log("order_refused", **rec)
        else:
            log("order_accepted", **rec)
            if not intent.get("close"):
                series = history.get(intent["symbol"]) or []
                entry_price[intent["symbol"]] = series[-1] if series else 0.0
                tranches[intent["symbol"]] = int(tranches.get(intent["symbol"], 0)) + 1
                entry_price[intent["symbol"] + ":at"] = time.time()
        results.append(rec)
        if not dry_run:
            save_state(state)
    state["last_cycle"] = now_iso()
    if not dry_run:
        save_state(state)
    log("cycle_done", equity=equity, positions=list(positions), intents=len(intents), executed=len([r for r in results if r.get('ok')]))
    return {"ok": True, "equity": equity, "results": results, "intents": intents}


def main() -> int:
    parser = argparse.ArgumentParser(description="Harborline Event Momentum live paper-trading bot")
    parser.add_argument("--once", action="store_true", help="run a single cycle and exit")
    parser.add_argument("--dry-run", action="store_true", help="decide but do not send orders")
    args = parser.parse_args()
    api_key = (os.environ.get("CT_API_KEY") or "").strip()
    commit8 = (os.environ.get("RACE_COMMIT8") or "").strip().lower()
    if not api_key:
        print("CT_API_KEY is required", file=sys.stderr)
        return 2
    if len(commit8) != 8 or any(c not in "0123456789abcdef" for c in commit8):
        print("RACE_COMMIT8 must be 8 hex characters", file=sys.stderr)
        return 2
    base_url = (os.environ.get("PREDICTED_API_URL") or "https://api.predicted.gg").strip()
    poll = max(60, int(os.environ.get("POLL_INTERVAL_SEC", "300")))
    api = Api(base_url, api_key)
    state = load_state()
    while True:
        try:
            run_once(api, state, commit8, dry_run=args.dry_run)
        except Exception as exc:
            log("cycle_error", error=str(exc)[:300])
        if args.once:
            break
        time.sleep(poll)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
