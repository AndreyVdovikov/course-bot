"""
Ежедневный отчёт админу: что произошло в боте за сутки.

Снимок цифр (snapshot) каждое утро сохраняется в Google Таблицу (вкладка «Отчёты»),
отчёт = сегодняшний снимок минус вчерашний + события с отметкой времени (кто пришёл, кто подписался).
"""
from __future__ import annotations

import time
from datetime import datetime
from zoneinfo import ZoneInfo

ACTIVE = {"active", "trialing"}
GRACE = {"past_due"}
ENDED = {"canceled", "unpaid", "incomplete_expired", "paused"}

LABELS = [  # ключ, подпись
    ("users", "👥 Всего в боте"),
    ("started", "✅ Подписались и начали курс (всего)"),
    ("not_subscribed", "🙈 Зашли, но не подписались"),
    ("learning", "📚 Сейчас проходят курс"),
    ("finished", "🎓 Прошли все уроки (получили оффер)"),
    ("paused", "⏸ Отписались от канала (курс на паузе)"),
    ("blocked", "🚫 Заблокировали бота"),
    ("paying", "💳 Платят за сообщество"),
    ("grace", "⚠️ Оплата не прошла (Stripe пробует ещё)"),
    ("ended", "❌ Отменили подписку"),
]


def snapshot(users: list[dict], n_lessons: int) -> dict:
    s = {k: 0 for k, _ in LABELS}
    s["ts"] = int(time.time())
    for u in users:
        s["users"] += 1
        st = u.get("sub_status")
        if u.get("started_at"):
            s["started"] += 1
        if u.get("blocked"):
            s["blocked"] += 1
        elif not u.get("started_at"):
            s["not_subscribed"] += 1
        elif u.get("paused"):
            s["paused"] += 1
        elif u.get("offer_sent") or (u.get("next_lesson") or 0) >= n_lessons:
            s["finished"] += 1
        else:
            s["learning"] += 1
        if st in ACTIVE:
            s["paying"] += 1
        elif st in GRACE:
            s["grace"] += 1
        elif st in ENDED:
            s["ended"] += 1
    return s


def _delta(cur: int, prev: dict | None, key: str) -> str:
    if not prev or key not in prev:
        return ""
    d = cur - int(prev[key])
    return f"  ({'+' if d > 0 else ''}{d})" if d else "  (без изменений)"


def report_text(users: list[dict], n_lessons: int, prev: dict | None, tz: str, title: str,
                chats: list[tuple[str, str, int]] | None = None) -> tuple[str, dict]:
    """chats — подписчики Telegram: [(ключ, название, число)], ключ вида "chat:-100…"."""
    cur = snapshot(users, n_lessons)
    for key, _, cnt in chats or []:
        cur[key] = cnt
    z = ZoneInfo(tz)
    now = datetime.now(z)
    since = int(prev["ts"]) if prev and prev.get("ts") else cur["ts"] - 24 * 3600
    since_txt = datetime.fromtimestamp(since, z).strftime("%d.%m %H:%M")

    new = [u for u in users if (u.get("joined_at") or 0) >= since]
    new_started = [u for u in users if (u.get("started_at") or 0) >= since]
    new_sub_of_new = [u for u in new if u.get("started_at")]

    out = [f"📊 <b>{title}</b>", f"<i>с {since_txt} по {now.strftime('%d.%m %H:%M')}</i>", ""]
    out.append("<b>За период:</b>")
    out.append(f"• Новых в боте: <b>{len(new)}</b>")
    if new:
        by_src: dict[str, int] = {}
        for u in new:
            k = u.get("source") or "direct"
            by_src[k] = by_src.get(k, 0) + 1
        out.append("   " + ", ".join(f"{k} {v}" for k, v in sorted(by_src.items(), key=lambda kv: -kv[1])))
    out.append(f"• Подписались и начали курс: <b>{len(new_started)}</b>")
    if new:
        conv = round(100 * len(new_sub_of_new) / len(new))
        out.append(f"• Конверсия новых «зашёл → подписался»: <b>{conv}%</b>")
    out.append("")
    out.append("<b>Сейчас всего</b>" + (" (изменение с прошлого отчёта):" if prev else ":"))
    for key, label in LABELS:
        out.append(f"{label}: <b>{cur[key]}</b>{_delta(cur[key], prev, key)}")

    if chats:
        out.append("\n<b>Telegram:</b>")
        for key, label, cnt in chats:
            out.append(f"{label}: <b>{cnt}</b>{_delta(cnt, prev, key)}")

    # прогресс по урокам у тех, кто учится
    learning = [u for u in users if u.get("started_at") and not u.get("blocked") and not u.get("paused")
                and not u.get("offer_sent") and (u.get("next_lesson") or 0) < n_lessons]
    if learning:
        dist = [sum(1 for u in learning if (u.get("next_lesson") or 0) == i + 1) for i in range(n_lessons)]
        out.append("\n<b>Кто на каком уроке</b> (получили урок №):")
        out.append("   " + " · ".join(f"{i + 1}: {c}" for i, c in enumerate(dist) if c))
    return "\n".join(out), cur
