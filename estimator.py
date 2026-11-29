"""
Эстимейтор для участников сообщества — без нейросети.

Мастер пишет «повесить тв 75 на кирпич, поменять смеситель, 2 комода» ->
бот разбивает текст на куски, по ключевым словам находит позиции в базе работ,
количество берёт из чисел («2 комода»), спорные места даёт выбрать кнопками.
Цены, суммы и время считает код строго по базе (Google Таблица «База работ»).
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

# Названия колонок в «Базе работ» (лист «Работы»)
C_ID, C_CAT, C_NAME, C_EN = "ID", "Категория", "Работа", "Work (для клиента, EN)"
C_UNIT, C_FROM, C_TO, C_DEF = "Ед.", "Цена от, $", "Цена до, $", "Цена по умолчанию, $"
C_TIME, C_IN, C_OUT, C_ASK = "Время, ч", "Что входит", "Не входит", "Уточнить у клиента"
C_LIC, C_KW = "Лицензия во Флориде", "Ключевые слова"

STOP = {"и", "в", "на", "с", "по", "за", "до", "для", "из", "у", "к", "от", "а", "но", "или",
        "надо", "нужно", "нужен", "нужна", "сделать", "поменять", "заменить", "установить", "поставить",
        "повесить", "собрать", "починить", "отремонтировать", "ещё", "еще", "также", "плюс", "мне", "клиенту",
        "клиент", "хочет", "просит", "штук", "шт", "штуки", "pcs", "x", "х", "the", "a", "and", "to"}
# повесить/собрать и т.п. убраны из поиска: они есть почти в любой задаче и только мешают

NUM_WORDS = {"один": 1, "одна": 1, "одну": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5,
             "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "пару": 2, "пара": 2}

# Синонимы, которые мастера пишут, а в базе их может не быть
SYNONYMS = {"телек": "телевизор", "телик": "телевизор", "теле": "телевизор", "тв": "телевизор",
            "кран": "смеситель", "люстру": "люстра", "люстры": "люстра", "дырку": "дыра", "дырки": "дыра",
            "фан": "вентилятор", "вентилятор": "вентилятор", "шкафы": "шкаф", "комоды": "комод", "комода": "комод"}


def _num(v, default=0.0) -> float:
    if v in (None, ""):
        return default
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace("$", "").replace(" ", "").replace(" ", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return default


def money(x: float) -> str:
    return f"${x:,.0f}".replace(",", " ")


def hours(x: float) -> str:
    return (f"{x:.1f}".rstrip("0").rstrip(".")) + " ч"


def tokens(text: str, synonyms: bool = True) -> list[str]:
    words = re.findall(r"[a-zа-яё0-9]+", text.lower().replace("ё", "е"))
    out = []
    for w in words:
        if synonyms:
            w = SYNONYMS.get(w, w)
        if w in STOP or w.isdigit():
            continue
        out.append(w)
    return out


def _stem(w: str) -> str:
    return w[:5] if len(w) > 5 else w


@dataclass
class Work:
    id: str
    cat: str
    name: str
    en: str
    unit: str
    price: float
    price_from: float
    price_to: float
    time: float
    includes: str
    excludes: str
    ask: str
    license: str
    words: set[str] = field(default_factory=set)      # из названия, EN, категории
    kwords: set[str] = field(default_factory=set)     # из колонки «Ключевые слова» (весят больше)

    @property
    def needs_license(self) -> bool:
        return bool(self.license) and self.license.strip() not in ("—", "-", "")


@dataclass
class Rules:
    min_check: float = 120
    markup: float = 0.15
    hourly: float = 80
    bundle_discount: float = 0.0


class PriceBase:
    def __init__(self):
        self.works: dict[str, Work] = {}
        self.order: list[str] = []
        self.rules = Rules()

    @property
    def ready(self) -> bool:
        return bool(self.works)

    def load(self, works_rows: list[dict], rules_rows: list[list]):
        works, order = {}, []
        for r in works_rows:
            wid = str(r.get(C_ID, "")).strip()
            name = str(r.get(C_NAME, "")).strip()
            if not wid or not name or wid.startswith("#"):
                continue
            w = Work(id=wid, cat=str(r.get(C_CAT, "")), name=name, en=str(r.get(C_EN, "") or name),
                     unit=str(r.get(C_UNIT, "") or "шт"),
                     price=_num(r.get(C_DEF)) or _num(r.get(C_FROM)),
                     price_from=_num(r.get(C_FROM)), price_to=_num(r.get(C_TO)),
                     time=_num(r.get(C_TIME)), includes=str(r.get(C_IN, "")), excludes=str(r.get(C_OUT, "")),
                     ask=str(r.get(C_ASK, "")), license=str(r.get(C_LIC, "")))
            w.kwords = {_stem(t) for t in tokens(str(r.get(C_KW, '')), synonyms=False)}
            w.words = {_stem(t) for t in tokens(f"{w.name} {w.en} {w.cat}", synonyms=False)} | w.kwords
            works[wid] = w
            order.append(wid)
        rules = Rules()
        for row in rules_rows[1:] if rules_rows else []:
            if len(row) < 2:
                continue
            label, val = str(row[0]).lower(), row[1]
            if "минимальн" in label:
                rules.min_check = _num(val, rules.min_check)
            elif "наценк" in label:
                rules.markup = _num(val, rules.markup)
            elif "часов" in label:
                rules.hourly = _num(val, rules.hourly)
            elif "скидк" in label:
                rules.bundle_discount = _num(val, rules.bundle_discount)
        self.works, self.order, self.rules = works, order, rules

    # ---------- поиск ----------
    def search(self, text: str, limit: int = 6) -> list[tuple[Work, int]]:
        toks = {_stem(t) for t in tokens(text)}
        if not toks:
            return []
        scored = []
        for wid in self.order:
            w = self.works[wid]
            score = 0
            for t in toks:
                if t in w.kwords or any(len(t) >= 4 and x.startswith(t) for x in w.kwords):
                    score += 2
                elif t in w.words or any(len(t) >= 4 and x.startswith(t) for x in w.words):
                    score += 1
            if score:
                scored.append((w, score))
        scored.sort(key=lambda x: -x[1])
        return scored[:limit]


def split_request(text: str) -> list[str]:
    """«тв на кирпич, смеситель и 2 комода» -> ['тв на кирпич', 'смеситель', '2 комода']"""
    parts = re.split(r"[\n,;]+|\s+\+\s+|\s+и\s+|\s+плюс\s+|\s+а также\s+|\d+[).]\s", text, flags=re.I)
    return [p.strip(" .-—") for p in parts if p and p.strip(" .-—")]


def parse_qty(chunk: str) -> int:
    """Количество: «2 комода», «комод x2», «пару полок». Большие числа (75 — размер ТВ) не считаем."""
    low = chunk.lower()
    m = re.search(r"(?:x|х|×)\s*(\d{1,2})\b", low) or re.search(r"\b(\d{1,2})\s*(?:x|х|×|шт|штук)", low)
    if m:
        return max(1, int(m.group(1)))
    for m in re.finditer(r"\b(\d{1,3})\b", low):
        n = int(m.group(1))
        if 1 <= n <= 20:
            return n
    for w in re.findall(r"[а-яё]+", low):
        if w in NUM_WORDS:
            return NUM_WORDS[w]
    return 1


@dataclass
class Match:
    chunk: str
    qty: int
    work: Work | None = None          # уверенно найдено
    options: list[Work] = field(default_factory=list)  # нужно выбрать


def analyze(base: PriceBase, text: str) -> list[Match]:
    res = []
    for chunk in split_request(text):
        qty = parse_qty(chunk)
        found = base.search(chunk)
        m = Match(chunk=chunk, qty=qty)
        if found:
            top = found[0][1]
            best = [w for w, s in found if s == top]
            if len(best) == 1 and (len(found) == 1 or found[1][1] < top):
                m.work = best[0]
            else:
                m.options = [w for w, _ in found[:5]]
        res.append(m)
    return res


# ---------- смета ----------
@dataclass
class Estimate:
    lines: list[tuple[Work, int]]
    base: PriceBase

    @property
    def subtotal(self) -> float:
        return sum(w.price * q for w, q in self.lines)

    @property
    def discount(self) -> float:
        r = self.base.rules.bundle_discount
        return round(self.subtotal * r) if r and len(self.lines) >= 3 else 0

    @property
    def total(self) -> float:
        return max(self.subtotal - self.discount, self.base.rules.min_check if self.lines else 0)

    @property
    def min_applied(self) -> bool:
        return bool(self.lines) and (self.subtotal - self.discount) < self.base.rules.min_check

    @property
    def time(self) -> float:
        return sum(w.time * q for w, q in self.lines)


def cart_text(base: PriceBase, cart: list[list]) -> str:
    if not cart:
        return "🧾 Смета пока пустая. Напиши, что нужно сделать — например: «тв 65 на гипсокартон, смеситель, 2 комода»."
    lines = ["🧾 <b>Смета (черновик)</b>"]
    for i, (wid, q) in enumerate(cart, 1):
        w = base.works.get(wid)
        if w:
            lines.append(f"{i}. {html.escape(w.name)} — {q} × {money(w.price)} = <b>{money(w.price * q)}</b>")
    est = Estimate([(base.works[wid], q) for wid, q in cart if wid in base.works], base)
    lines.append(f"\nПока: <b>{money(est.total)}</b> · ~{hours(est.time)}")
    lines.append("Допиши ещё работы сообщением или жми «✅ Готово».")
    return "\n".join(lines)


def final_text(base: PriceBase, cart: list[list]) -> tuple[str, str]:
    """Возвращает (смета для мастера, сообщение клиенту на английском)."""
    est = Estimate([(base.works[wid], q) for wid, q in cart if wid in base.works], base)
    r = base.rules
    out = ["🧾 <b>Смета</b> (только работа, материалы клиента)\n"]
    for w, q in est.lines:
        out.append(f"• {html.escape(w.id)} {html.escape(w.name)} — {q} × {money(w.price)} = <b>{money(w.price * q)}</b>"
                   f"  <i>(рынок {money(w.price_from)}–{money(w.price_to)})</i>")
    if est.discount:
        out.append(f"• Скидка за пакет работ: −{money(est.discount)}")
    out.append(f"\n<b>Итого: {money(est.total)}</b> · ~{hours(est.time)} работы")
    if est.min_applied:
        out.append(f"<i>Сумма поднята до минимального чека {money(r.min_check)}.</i>")
    out.append(f"<i>Если материалы покупаешь ты — их стоимость + {round(r.markup * 100)}%.</i>")

    asks = []
    for w, _ in est.lines:
        for a in re.split(r"[?;]\s*|,\s*(?=[А-ЯA-Z])", w.ask):
            a = a.strip(" .")
            if a and a not in asks:
                asks.append(a)
    if asks:
        out.append("\n❓ <b>Уточни у клиента:</b> " + html.escape("; ".join(asks[:8])) + ".")
    lic = [w for w, _ in est.lines if w.needs_license]
    if lic:
        out.append("\n⚠️ <b>Лицензия:</b> " + "; ".join(f"{html.escape(w.name)} — {html.escape(w.license)}" for w in lic))

    client = ["Hi! Here's the estimate for your project:", ""]
    for w, q in est.lines:
        client.append(f"— {w.en}{f' ×{q}' if q > 1 else ''}: {money(w.price * q)}")
    if est.discount:
        client.append(f"— Bundle discount: −{money(est.discount)}")
    client += ["", f"Total: {money(est.total)} (labor only, materials not included)."]
    if est.min_applied:
        client.append(f"(Includes our minimum service charge of {money(r.min_check)}.)")
    client += ["", "Let me know a day and time that works for you!"]
    return "\n".join(out), "\n".join(client)
