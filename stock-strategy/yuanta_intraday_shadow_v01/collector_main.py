#!/usr/bin/env python3
"""Interactive, read-only Stage A Top30 Yuanta quote collector."""

from __future__ import annotations

from datetime import datetime
import argparse
import getpass
import json
import os
from pathlib import Path
import threading
import time

from .collector import (
    AppendOnlyRun,
    DEFAULT_RUNTIME_DIR,
    load_stage_a_watchlist,
    market_context_items,
    subscription_items,
    utc_now,
)
from .main import DEFAULT_VENDOR_DIR, _dragged_path, _load_api, _normalise_account, _safe_text
from expanded_shadow_universe_v01.subscriptions import batches, deduplicate_items


from .quote_health import MAX_RECONNECTS, TAIPEI, QuoteHealth


LOGIN_QUERY_ERRORS = {
    3: "尚未登入", 4: "登入帳號錯誤", 5: "功能或權限異常",
    7: "SocketRPRead 失敗", 9: "加簽或憑證異常", 11: "帳號資訊異常",
}
LOGIN_CONNECT_WAIT_SECONDS = 15
LOGIN_RETRY_DELAYS = (5, 10, 20)
QUOTE_CALLBACK_NAMES = frozenset({
    "SubscribeStockTick",
    "SubscribeStocktick",
    "SubscribeFiveTickA",
})
BROKER_CLEANUP_TIMEOUT_SECONDS = 10.0


def _is_quote_callback(name: str) -> bool:
    """Ignore subscription/system responses that do not carry quote rows."""
    return str(name) in QUOTE_CALLBACK_NAMES


def _bounded_broker_cleanup(
    api,
    *,
    account: str,
    language,
    tick_lists: list,
    book_lists: list,
    watch_lists=(),
    logged_in: bool,
    opened: bool,
    timeout_seconds: float = BROKER_CLEANUP_TIMEOUT_SECONDS,
) -> bool:
    """Best-effort vendor cleanup that cannot block archive finalization.

    The caller fences the old callbacks before cleanup. A timeout or failed
    Close/Dispose prevents a replacement connection. At final shutdown the
    archive is already sealed before entering vendor code.
    """
    finished = threading.Event()
    closed_cleanly = True

    def cleanup() -> None:
        nonlocal closed_cleanly
        try:
            for stock_list in tick_lists:
                try:
                    api.UnSubscribeStockTick(account, stock_list, language)
                except Exception:
                    pass
            for book_list in book_lists:
                try:
                    api.UnSubscribeFiveTickA(account, book_list, language)
                except Exception:
                    pass
            for watch in watch_lists:
                try:
                    api.UnSubscribeWatchlistAll(account, watch, language)
                except Exception:
                    pass
            if logged_in:
                try:
                    api.LogOut()
                except Exception:
                    pass
            if opened:
                try:
                    if api.Close() is False:
                        closed_cleanly = False
                except Exception:
                    closed_cleanly = False
            try:
                api.Dispose()
            except Exception:
                closed_cleanly = False
        finally:
            finished.set()

    worker = threading.Thread(
        target=cleanup,
        name="yuanta-shadow-broker-cleanup",
        daemon=True,
    )
    worker.start()
    return finished.wait(max(0.01, float(timeout_seconds))) and closed_cleanly


def _connect_and_login(
    api_types,
    *,
    on_response,
    pfx: Path,
    pfx_password: str,
    account: str,
    trading_password: str,
    login_event: threading.Event,
    login_state: dict[str, object],
    progress_callback=None,
    sleep=time.sleep,
    quote_clock=None,
):
    """Open a fresh API connection for every bounded login attempt."""
    attempts = len(LOGIN_RETRY_DELAYS) + 1
    last_reason = "登入未成功"
    attempt_lock = threading.RLock()
    for attempt in range(1, attempts + 1):
        api = None
        token = object()
        connected = threading.Event()
        connection_code = None
        login_pending = True
        login_event.clear()
        login_state.update({"ok": False, "code": ""})
        try:
            api = api_types["Trader"]()
            api.SetLogType(api_types["LogType"].NONE)

            def callback(*args, expected=token):
                nonlocal connection_code
                entry = quote_clock() if quote_clock is not None else None
                with attempt_lock:
                    if token is expected:
                        if int(args[0]) == 0 and int(args[1]) in (1, 2, 3, 4, 5):
                            connection_code = int(args[1])
                            if connection_code == 1:
                                connected.set()
                            else:
                                connected.clear()
                            print(f"{utc_now()} 行情 SDK 連線狀態碼 {connection_code}", flush=True)
                        elif login_pending and int(args[0]) == 1 and int(args[1]) in LOGIN_QUERY_ERRORS:
                            index = int(args[1])
                            print(f"{utc_now()} 登入嘗試 {attempt}，SDK 查詢回應碼 {index}"
                                  f"（{LOGIN_QUERY_ERRORS[index]}）", flush=True)
                        if entry is None:
                            on_response(*args)
                        else:
                            on_response(*args, entry=entry)

            api.OnResponse += callback
            print(f"正在開啟連線……（登入嘗試 {attempt}/{attempts}）")
            api.Open(api_types["Environment"].PROD)
            # Some SDK builds omit the Connect event. Keep a bounded fallback
            # for those builds while allowing a slow Open to finish first.
            for _ in range(LOGIN_CONNECT_WAIT_SECONDS):
                if connected.is_set():
                    break
                sleep(1)
            print(f"{utc_now()} 登入嘗試 {attempt}，呼叫 Login，已收到連線通知={connected.is_set()}", flush=True)
            accepted = bool(api.Login(str(pfx), pfx_password, account, trading_password))
            if not accepted:
                last_reason = f"API未接受登入請求（連線狀態碼 {connection_code if connection_code is not None else '未回報'}）"
            elif not login_event.wait(20):
                last_reason = "登入回應逾時"
            elif not bool(login_state["ok"]):
                code = str(login_state.get("code") or "UNKNOWN")
                last_reason = f"登入回應失敗 code={code}"
            else:
                login_pending = False
                return api
        except Exception as exc:
            last_reason = f"{type(exc).__name__}: {exc}"

        if api is not None:
            with attempt_lock:
                token = None
            if not _bounded_broker_cleanup(api, account=account, language=None, tick_lists=[],
                                           book_lists=[], logged_in=False, opened=True):
                raise RuntimeError("PRIOR_LOGIN_CONNECTION_CLOSE_UNCONFIRMED")
        if attempt < attempts:
            delay = LOGIN_RETRY_DELAYS[attempt - 1]
            print(f"登入未成功：{last_reason}；{delay}秒後重建連線再試。")
            if progress_callback:
                progress_callback({
                    "type": "LOGIN_RETRY", "attempt": attempt,
                    "next_attempt": attempt + 1, "delay_seconds": delay,
                    "reason": last_reason,
                })
            sleep(delay)
    raise RuntimeError(f"{last_reason}（已重試{len(LOGIN_RETRY_DELAYS)}次）")


def _quote_time(value) -> str:
    try:
        return f"{int(value.bytHour):02d}:{int(value.bytMin):02d}:{int(value.bytSec):02d}.{int(value.ushtMSec):03d}"
    except Exception:
        return ""


def _book_payload(value) -> dict:
    flag = _safe_text(value.IndexFlag)
    payload = {"index_flag": flag}
    for suffix in ("20", "21", "42", "43"):
        if suffix not in flag:
            continue
        nested = getattr(value, f"IndexFlag_{suffix}", None)
        if nested is not None:
            payload["prices"] = [_safe_text(getattr(nested, f"Price{i}")) for i in range(1, 6)]
            payload["volumes"] = [_safe_text(getattr(nested, f"Vol{i}")) for i in range(1, 6)]
            return payload
    for suffix in ("50", "51"):
        if suffix not in flag:
            continue
        nested = getattr(value, f"IndexFlag_{suffix}", None)
        if nested is not None:
            payload["buy_prices"] = [_safe_text(getattr(nested, f"BuyPrice{i}")) for i in range(1, 6)]
            payload["buy_volumes"] = [_safe_text(getattr(nested, f"BuyVol{i}")) for i in range(1, 6)]
            payload["sell_prices"] = [_safe_text(getattr(nested, f"SellPrice{i}")) for i in range(1, 6)]
            payload["sell_volumes"] = [_safe_text(getattr(nested, f"SellVol{i}")) for i in range(1, 6)]
            return payload
    payload["value"] = _safe_text(getattr(value, "Value", ""))
    return payload


def _vendor_subscription_lists(api_types, items, kind: str):
    """Create vendor lists that never exceed the documented 200-item limit."""
    if kind not in {"tick", "book"}:
        raise ValueError(kind)
    result = []
    enums = {"TWSE": api_types["Market"].TWSE, "TPEX": api_types["Market"].TWOTC}
    model_name = "StockTick" if kind == "tick" else "FiveTickA"
    for group in batches(list(items)):
        vendor_list = api_types["List"][api_types[model_name]]()
        for item in group:
            value = api_types[model_name]()
            value.MarketType = enums[item.market]
            value.StockCode = item.stock_id
            vendor_list.Add(value)
        result.append(vendor_list)
    return result


def run(
    api_types,
    *,
    seconds: int,
    runtime_dir: Path,
    credentials: dict[str, str] | None = None,
    stop_event: threading.Event | None = None,
    progress_callback=None,
    compress: bool = False,
    expanded_universe: tuple[dict, list] | None = None,
    realtime_observer=None,
    recovery_credentials=None,
    recording=None,
) -> int:
    seal, items, provenance = load_stage_a_watchlist()
    print(f"Stage A seal：{seal['signal_date']}｜{seal['seal_hash'][:12]}｜30檔")
    print(f"市場別：TWSE {sum(x.market == 'TWSE' for x in items)}｜TPEx {sum(x.market == 'TPEX' for x in items)}")
    print("模式：PROD只讀行情；不含任何委託類別或下單函式。")

    if credentials is None:
        pfx_text = input("請把.pfx憑證拖到此視窗後按Enter：")
        pfx_password = getpass.getpass("憑證密碼（不會顯示）：")
        account_text = input("元大證券帳號（不是CMA帳號）：")
        trading_password = getpass.getpass("證券電子交易密碼（不會顯示）：")
    else:
        pfx_text = credentials.get("pfx", "")
        pfx_password = credentials.get("pfx_password", "")
        account_text = credentials.get("account", "")
        trading_password = credentials.get("trading_password", "")
        credentials.update({"pfx_password": "", "trading_password": ""})
    pfx = _dragged_path(pfx_text)
    if not pfx.is_file() or pfx.suffix.lower() != ".pfx":
        print("找不到有效的.pfx憑證。")
        return 2
    try:
        account = _normalise_account(account_text)
    except ValueError as exc:
        print(exc)
        return 2
    if not pfx_password or not trading_password:
        print("密碼不可空白。")
        return 2

    expanded_seal, expanded_items = expanded_universe or (None, [])
    artifact = AppendOnlyRun(
        runtime_dir, seal, items, provenance, compress=compress, compression_level=1,
        expanded_seal=expanded_seal, expanded_items=expanded_items,
    )
    if realtime_observer is not None:
        try:
            realtime_observer.start(
                run_dir=artifact.run_dir,
                run_id=artifact.run_id,
                expanded_items=expanded_items,
            )
        except Exception as exc:
            print(f"即時擴大池影子觀察器未啟動：{type(exc).__name__}")
            realtime_observer = None
    meta = {x.stock_id: x for x in items}
    expanded_meta = {x.stock_id: x for x in expanded_items}
    context_meta = {x.stock_id: x for x in market_context_items()}
    subscribed_items = deduplicate_items(
        subscription_items(items), expanded_items,
    )
    login_event = threading.Event()
    login_state: dict[str, object] = {"ok": False, "code": ""}
    api = None
    opened = logged_in = False
    subscribed_tick_lists = []
    subscribed_book_lists = []
    subscribed_watch_lists = []
    stock_lists = book_lists = []
    started_at = utc_now()
    final_status = "FAILED"
    error_type = ""
    accepting_callbacks = True
    generation = 0
    dispatch_lock = threading.RLock()
    health = QuoteHealth(artifact.run_dir) if recovery_credentials else None
    reconnects = 0

    def on_response(int_mark, _index, response_name, _handle, value, *, entry=None):
        if not accepting_callbacks:
            return
        name = _safe_text(response_name)
        stock_id = ""
        callback_phase = "DISPATCH"
        try:
            if int(int_mark) == 1 and name == "Login":
                callback_phase = "LOGIN_RESPONSE"
                code = _safe_text(value.LoginStatus.MsgCode)
                login_state.update({"ok": code in {"0001", "00001"}, "code": code})
                print(f"登入結果：{code}｜{_safe_text(value.LoginStatus.MsgContent)}｜帳戶筆數 {_safe_text(value.LoginStatus.Count)}")
                if progress_callback:
                    progress_callback({"type": "LOGIN", "ok": login_state["ok"], "code": code})
                login_event.set()
                return
            if int(int_mark) != 2:
                return
            # Yuanta may emit other int_mark=2 subscription/system responses.
            # They are not malformed quote callbacks and must not pollute the
            # data-quality error count.
            if recording is not None and name.lower() == "subscribewatchlistall":
                recording.native.receive(value, entry)
                return
            if not _is_quote_callback(name):
                return
            callback_phase = "SYMBOL_ROUTING"
            stock_id = _safe_text(getattr(value, "StkCode", ""))
            item = meta.get(stock_id)
            expanded_item = expanded_meta.get(stock_id)
            context_item = context_meta.get(stock_id)
            if item is None and expanded_item is None and context_item is None:
                artifact.callback_error(
                    "UNKNOWN_WATCHLIST_SYMBOL",
                    callback_name=name,
                    stock_id=stock_id,
                    phase=callback_phase,
                )
                return
            received_at = utc_now()

            def base_for(current, *, role: str) -> dict:
                return {
                    "received_at": received_at,
                    "signal_date": seal["signal_date"],
                    "stock_id": stock_id,
                    "stock_name": current.stock_name,
                    "market": current.market,
                    "stage_a_rank": current.rank if role == "STAGE_A_CANDIDATE" else None,
                    "stage_a_score": current.score if role == "STAGE_A_CANDIDATE" else None,
                    "role": role,
                }

            if name in {"SubscribeStockTick", "SubscribeStocktick"}:
                callback_phase = "STOCK_TICK_PAYLOAD"
                payload = {
                    "event_type": "STOCK_TICK", "quote_time": _quote_time(value.Time),
                    "serial_no": int(value.SerialNo), "buy_price": _safe_text(value.BuyPrice),
                    "sell_price": _safe_text(value.SellPrice), "deal_price": _safe_text(value.DealPrice),
                    "deal_volume": _safe_text(value.DealVol), "in_out_flag": _safe_text(value.InOutFlag),
                    "tick_type": _safe_text(value.Type),
                }
                if recording is not None:
                    payload.update(recording.fields(value, payload, stock_id, entry))
                if health is not None:
                    health.observe_trade(payload, received_at)
                if item is not None:
                    callback_phase = "STOCK_TICK_STAGE_A_APPEND"
                    artifact.append("ticks", {
                        **base_for(item, role="STAGE_A_CANDIDATE"), **payload,
                    })
                if expanded_item is not None:
                    callback_phase = "STOCK_TICK_EXPANDED_SHADOW_APPEND"
                    expanded_event = {
                        **base_for(expanded_item, role="EXPANDED_SHADOW_CANDIDATE"),
                        "expanded_rank": expanded_item.rank,
                        "industry": expanded_item.industry,
                        "industry_code": expanded_item.industry_code,
                        **payload,
                    }
                    artifact.append("expanded_ticks", expanded_event)
                    if realtime_observer is not None:
                        realtime_observer.offer("expanded_ticks", expanded_event)
                if context_item is not None:
                    callback_phase = "STOCK_TICK_MARKET_CONTEXT_APPEND"
                    context_event = {
                        **base_for(context_item, role="MARKET_BENCHMARK"), **payload,
                    }
                    artifact.append("market_context_ticks", context_event)
                    if realtime_observer is not None:
                        realtime_observer.offer("market_context_ticks", context_event)
            elif name == "SubscribeFiveTickA":
                callback_phase = "FIVE_LEVEL_PAYLOAD"
                payload = {"event_type": "FIVE_LEVEL", **_book_payload(value)}
                if recording is not None:
                    payload.update(recording.fields(value, payload, stock_id, entry))
                if item is not None:
                    callback_phase = "FIVE_LEVEL_STAGE_A_APPEND"
                    artifact.append("books", {
                        **base_for(item, role="STAGE_A_CANDIDATE"), **payload,
                    })
                if expanded_item is not None:
                    callback_phase = "FIVE_LEVEL_EXPANDED_SHADOW_APPEND"
                    expanded_event = {
                        **base_for(expanded_item, role="EXPANDED_SHADOW_CANDIDATE"),
                        "expanded_rank": expanded_item.rank,
                        "industry": expanded_item.industry,
                        "industry_code": expanded_item.industry_code,
                        **payload,
                    }
                    artifact.append("expanded_books", expanded_event)
                    if realtime_observer is not None:
                        realtime_observer.offer("expanded_books", expanded_event)
                if context_item is not None:
                    callback_phase = "FIVE_LEVEL_MARKET_CONTEXT_APPEND"
                    context_event = {
                        **base_for(context_item, role="MARKET_BENCHMARK"), **payload,
                    }
                    artifact.append("market_context_books", context_event)
                    if realtime_observer is not None:
                        realtime_observer.offer("market_context_books", context_event)
        except Exception as exc:
            artifact.callback_error(
                type(exc).__name__,
                callback_name=name,
                stock_id=stock_id,
                phase=callback_phase,
            )

    def connect(pfx_password, trading_password):
        nonlocal api, opened, logged_in, stock_lists, book_lists
        current = generation

        def dispatch(*args, entry=None):
            with dispatch_lock:
                if current == generation and accepting_callbacks:
                    on_response(*args, entry=entry)

        api = _connect_and_login(
            api_types,
            on_response=dispatch,
            quote_clock=recording.clock if recording is not None else None,
            pfx=pfx,
            pfx_password=pfx_password,
            account=account,
            trading_password=trading_password,
            login_event=login_event,
            login_state=login_state,
            progress_callback=progress_callback,
        )
        opened = True
        logged_in = True

        if recording is not None:
            recording.native.reset()
        stock_lists = _vendor_subscription_lists(api_types, subscribed_items, "tick")
        book_lists = _vendor_subscription_lists(api_types, subscribed_items, "book")
        for stock_list in stock_lists:
            if api.SubscribeStockTick(account, stock_list, api_types["Language"].UTF8) is False:
                raise RuntimeError("TICK_SUBSCRIPTION_REJECTED")
            subscribed_tick_lists.append(stock_list)
        for book_list in book_lists:
            if api.SubscribeFiveTickA(account, book_list, api_types["Language"].UTF8) is False:
                raise RuntimeError("BOOK_SUBSCRIPTION_REJECTED")
            subscribed_book_lists.append(book_list)
        if recording is not None:
            from .native_volumes import subscription_lists
            try:
                for watch in subscription_lists(api_types, subscribed_items):
                    recording.native.counts["requested_batches"] += 1
                    if not api.SubscribeWatchlistAll(account, watch, api_types["Language"].UTF8):
                        raise RuntimeError("VOLUME_SUBSCRIPTION_REJECTED")
                    subscribed_watch_lists.append(watch)
                    recording.native.counts["accepted_batches"] += 1
            except Exception as exc:
                recording.native.counts["subscription_failures"] += 1
                print("G4 native volumes NOT_READY", type(exc).__name__, flush=True)

    def recover(now, reason):
        nonlocal generation, realtime_observer, reconnects, api, opened, logged_in
        with dispatch_lock:
            generation += 1
            health.gap(now, reason)
        artifact.register_artifact(health.path)
        if progress_callback:
            progress_callback({"type": "STREAM_GAP", "reason": reason, "reconnects": reconnects})
        if health.attempts and health.attempts[-1]["state"] == "AWAITING_QUOTES":
            health.attempts[-1]["state"] = "NO_RECOVERY"
        if reconnects < MAX_RECONNECTS:
            health.attempts.append(dict(at=now.isoformat(), reason=reason, state="CLOSING"))
        health.write()
        if realtime_observer is not None:
            realtime_observer.invalidate("COLLECTION_GAP")
            for observer_path in realtime_observer.close():
                artifact.register_artifact(observer_path)
            realtime_observer = None
        if reconnects >= MAX_RECONNECTS:
            raise RuntimeError("QUOTE_RECOVERY_EXHAUSTED")
        old_api, api = api, None
        cleaned = _bounded_broker_cleanup(
            old_api, account=account, language=api_types["Language"].UTF8,
            tick_lists=subscribed_tick_lists, book_lists=subscribed_book_lists,
            watch_lists=subscribed_watch_lists,
            logged_in=logged_in, opened=opened)
        if not cleaned:
            raise RuntimeError("PRIOR_QUOTE_CONNECTION_CLOSE_UNCONFIRMED")
        opened = logged_in = False
        subscribed_tick_lists.clear()
        subscribed_book_lists.clear()
        subscribed_watch_lists.clear()
        fresh = recovery_credentials()
        try:
            if _normalise_account(fresh["account"]) != account or _dragged_path(fresh["pfx"]) != pfx:
                raise RuntimeError("QUOTE_RECOVERY_IDENTITY_CHANGED")
            reconnects += 1
            health.attempts[-1]["state"] = "CONNECTING"
            health.write()
            print(f"行情缺口 {reason}，第 {reconnects} 次重建原行情訂閱。",flush=True)
            health.reset()
            connect(fresh["pfx_password"], fresh["trading_password"])
            health.attempts[-1]["state"] = "AWAITING_QUOTES"
            health.write()
        finally:
            fresh.clear()

    try:
        connect(pfx_password, trading_password)
        pfx_password = trading_password = ""
        print(
            f"Top30 + 0050 + 擴大紙上池，共 {len(subscribed_items)} 檔逐筆與五檔訂閱已送出，"
            f"逐筆 {len(stock_lists)} 批、五檔 {len(book_lists)} 批；"
            f"收集 {seconds} 秒。按 Control-C 可安全停止。"
        )
        if progress_callback:
            progress_callback({
                "type": "SUBSCRIBED",
                "watchlist_count": len(items),
                "market_context_count": len(context_meta),
                "subscription_count": len(subscribed_items),
                "expanded_shadow_count": len(expanded_items),
                "tick_subscription_batches": len(stock_lists),
                "book_subscription_batches": len(book_lists),
                "seconds": seconds,
            })
        deadline = time.monotonic() + seconds
        next_report = time.monotonic() + 30
        next_check = time.monotonic()
        flushed = {}
        while time.monotonic() < deadline:
            if stop_event is not None and stop_event.is_set():
                final_status = "STOPPED_BY_USER"
                print("收到停止要求，正在安全解除訂閱並封存本次資料。")
                return 130
            time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))
            if time.monotonic() >= next_check:
                next_check = time.monotonic() + 2
                if compress:
                    artifact.flush_pending_quotes(flushed)
                if health is not None:
                    with dispatch_lock:
                        now = datetime.now(TAIPEI)
                        books = sum(artifact.counts[k] for k in ("books", "expanded_books","market_context_books"))
                        reason = health.inspect(now, books)
                    if reason:
                        recover(now, reason)
            if time.monotonic() >= next_report:
                print(
                    f"目前事件：Top30逐筆 {artifact.counts['ticks']}｜Top30五檔 {artifact.counts['books']}｜"
                    f"0050逐筆 {artifact.counts['market_context_ticks']}｜"
                    f"0050五檔 {artifact.counts['market_context_books']}｜"
                    f"擴大池逐筆 {artifact.counts['expanded_ticks']}｜"
                    f"擴大池五檔 {artifact.counts['expanded_books']}"
                )
                if health is not None:
                    with dispatch_lock:
                        lagged = health.delayed_trades
                        maximum = health.max_delay_seconds
                    print(f"有效逐筆累計延遲超過5秒 {lagged} 筆，最大延遲 {maximum:.2f} 秒", flush=True)
                if progress_callback:
                    progress_callback({"type": "PROGRESS", **artifact.counts, "remaining_seconds": max(0, int(deadline - time.monotonic()))})
                next_report += 30
        final_status = "PARTIAL_SESSION" if health and health.gaps else "COMPLETE"
        return 0
    except KeyboardInterrupt:
        final_status = "INTERRUPTED"
        print("使用者停止，正在安全解除訂閱並封存本次資料。")
        return 130
    except Exception as exc:
        if health and health.gaps:
            final_status = "PARTIAL_SESSION"
            health.failure = str(exc) if str(exc) in {
                "QUOTE_RECOVERY_EXHAUSTED", "PRIOR_QUOTE_CONNECTION_CLOSE_UNCONFIRMED",
                "QUOTE_RECOVERY_IDENTITY_CHANGED", "TICK_SUBSCRIPTION_REJECTED",
                "BOOK_SUBSCRIPTION_REJECTED"} else type(exc).__name__
            health.write()
        error_type = type(exc).__name__
        print(f"收集失敗：{error_type}: {exc}")
        return 1
    finally:
        # Fence new callbacks first.  finalize() takes the same artifact lock,
        # so any callback already writing completes before file handles close.
        # The manifest must be durable before calling vendor cleanup methods:
        # those methods may block indefinitely after the close.
        with dispatch_lock:
            accepting_callbacks = False
        pfx_password = trading_password = ""
        try:
            if realtime_observer is not None:
                try:
                    for observer_path in realtime_observer.close():
                        artifact.register_artifact(observer_path)
                except Exception:
                    # The optional research observer is isolated from the raw
                    # quote archive and must never make collection untruthful.
                    pass
            if health is not None:
                latency_path = artifact.run_dir / "trade_latency.json"
                latency_path.write_text(json.dumps(health.latency_summary(), sort_keys=True))
                artifact.register_artifact(latency_path)
            if recording is not None:
                try:
                    artifact.register_artifact(recording.seal(artifact.run_dir))
                except Exception as exc:
                    print("G4 recording NOT_READY", type(exc).__name__)
            manifest = artifact.finalize(status=final_status, started_at=started_at, ended_at=utc_now(), error_type=error_type,
                                         stream_health=health.summary() if health else None)
            print(json.dumps(manifest, ensure_ascii=False, indent=2))
            if progress_callback:
                progress_callback({"type": "FINAL", "manifest": manifest, "run_dir": str(artifact.run_dir)})
        finally:
            if api is not None:
                cleanup_ok = _bounded_broker_cleanup(
                    api,
                    account=account,
                    language=api_types["Language"].UTF8,
                    tick_lists=subscribed_tick_lists,
                    book_lists=subscribed_book_lists,
                    watch_lists=subscribed_watch_lists,
                    logged_in=logged_in,
                    opened=opened,
                )
                if not cleanup_ok:
                    print(
                        "警告：元大解除訂閱／登出清理逾時；行情封存已先完成，程序將結束。",
                        flush=True,
                    )


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Stage A Top30 元大即時行情 append-only 收集器")
    parser.add_argument("--seconds", type=int, default=300)
    parser.add_argument("--runtime-dir", type=Path, default=DEFAULT_RUNTIME_DIR)
    parser.add_argument("--vendor-dir", type=Path, default=Path(os.environ.get("YUANTA_SPARK_API_DIR", DEFAULT_VENDOR_DIR)))
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    if not 10 <= args.seconds <= 18000:
        print("seconds必須介於10至18000。")
        return 2
    try:
        return run(_load_api(args.vendor_dir.resolve()), seconds=args.seconds, runtime_dir=args.runtime_dir.resolve())
    except Exception as exc:
        print(f"啟動失敗：{type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
