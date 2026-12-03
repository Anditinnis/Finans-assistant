import logging
import os
import re
import tempfile
import threading
import time
from decimal import Decimal, InvalidOperation

import requests
import vk_api
from dotenv import load_dotenv
from vk_api.bot_longpoll import VkBotEventType, VkBotLongPoll
from vk_api.keyboard import VkKeyboard, VkKeyboardColor
from vk_api.utils import get_random_id

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(name)s: %(message)s',
)
logger = logging.getLogger('vk-bot')

VK_TOKEN = os.getenv("VK_TOKEN")
API_URL = os.getenv("API_URL", "http://127.0.0.1:8000")
API_SECRET_KEY = os.getenv("API_SECRET_KEY")
SITE_URL = os.getenv("SITE_URL", "https://nanl7lct-django-budget-project.apps-1.websson.cloud")

GROUP_ID = 243085760

if not VK_TOKEN:
    raise RuntimeError("VK_TOKEN не найден в .env")
if not API_SECRET_KEY:
    raise RuntimeError("API_SECRET_KEY не найден в .env")

vk_session = vk_api.VkApi(token=VK_TOKEN)
vk = vk_session.get_api()
longpoll = VkBotLongPoll(vk_session, GROUP_ID, wait=25)

logger.info("VK-бот запущен!")

user_states = {}


# ============================================================
# УТИЛИТЫ
# ============================================================
def touch_heartbeat():
    try:
        with open('bot_heartbeat.txt', 'w') as f:
            f.write(str(time.time()))
    except Exception:
        pass


def heartbeat_loop():
    while True:
        touch_heartbeat()
        time.sleep(60)


threading.Thread(target=heartbeat_loop, daemon=True).start()

def api_post(path, data):
    try:
        return requests.post(
            f"{API_URL}{path}",
            json=data,
            headers={"x-api-key": API_SECRET_KEY},
            timeout=10
        )
    except requests.RequestException as e:
        logger.error("API POST %s: %s", path, e)
        return None


def api_get(path, params=None):
    try:
        return requests.get(
            f"{API_URL}{path}",
            params=params,
            headers={"x-api-key": API_SECRET_KEY},
            timeout=10
        )
    except requests.RequestException as e:
        logger.error("API GET %s: %s", path, e)
        return None


def is_vk_linked(vk_id):
    resp = api_get(f"/api/users/by-vk/{vk_id}/")
    return resp is not None and resp.status_code == 200


def get_vk_avatar_url(vk_id):
    """Получает ссылку на аватар пользователя ВК."""
    try:
        user_info = vk.method("users.get", {
            "user_ids": vk_id,
            "fields": "photo_200"
        })
        if user_info and user_info[0].get('photo_200'):
            return user_info[0]['photo_200']
    except Exception:
        logger.exception("Не удалось получить аватар VK для %s", vk_id)
    return None


def send(vk_user_id, text, keyboard=None, attachment=None):
    try:
        params = {
            "user_id": vk_user_id,
            "message": text,
            "random_id": get_random_id(),
        }
        if keyboard is not None:
            params["keyboard"] = keyboard.get_keyboard()
        if attachment:
            params["attachment"] = attachment
        vk.messages.send(**params)
    except Exception:
        logger.exception("Не удалось отправить сообщение %s", vk_user_id)


def make_main_keyboard():
    kb = VkKeyboard(one_time=False, inline=False)
    kb.add_button("💰 Баланс", color=VkKeyboardColor.PRIMARY)
    kb.add_button("➕ Добавить трату", color=VkKeyboardColor.NEGATIVE)
    kb.add_line()
    kb.add_button("💵 Добавить доход", color=VkKeyboardColor.POSITIVE)
    kb.add_button("📊 График", color=VkKeyboardColor.PRIMARY)
    kb.add_line()
    kb.add_button("🌐 Сайт", color=VkKeyboardColor.SECONDARY)
    kb.add_button("🔗 Привязать ВК", color=VkKeyboardColor.SECONDARY)
    kb.add_line()
    kb.add_button("ℹ️ Помощь", color=VkKeyboardColor.SECONDARY)
    kb.add_button("🧹 Очистить чат", color=VkKeyboardColor.NEGATIVE)
    return kb


def make_cancel_inline():
    kb = VkKeyboard(inline=True)
    kb.add_button("⬅️ Отмена", color=VkKeyboardColor.SECONDARY)
    return kb


# ============================================================
# ГРАФИКИ (данные берём с сайта, в ВК отправляем фотографиями)
# ============================================================
CHART_COLORS = [
    '#6366f1', '#8b5cf6', '#ec4899', '#06b6d4', '#10b981',
    '#f59e0b', '#ef4444', '#14b8a6', '#a855f7', '#3b82f6',
]
HEX_COLOR_RE = re.compile(r'^#[0-9a-fA-F]{6}$')

CHART_TYPE_BUTTONS = {
    "🍩 категории": "category",
    "📈 динамика": "monthly",
    "📅 по дням": "weekday",
    "📊 все графики": "all",
}
PERIOD_BUTTONS = {
    "🗓 месяц": "month",
    "🗓 квартал": "quarter",
    "🗓 год": "year",
    "🗓 всё время": "all",
}
PERIOD_LABELS = {
    "month": "текущий месяц",
    "quarter": "квартал",
    "year": "год",
    "all": "всё время",
}


def make_chart_keyboard(chart_type="all", period="month"):
    kb = VkKeyboard(one_time=False, inline=False)
    kb.add_button(
        "🍩 Категории",
        color=VkKeyboardColor.POSITIVE if chart_type == "category" else VkKeyboardColor.PRIMARY,
    )
    kb.add_button(
        "📈 Динамика",
        color=VkKeyboardColor.POSITIVE if chart_type == "monthly" else VkKeyboardColor.PRIMARY,
    )
    kb.add_line()
    kb.add_button(
        "📅 По дням",
        color=VkKeyboardColor.POSITIVE if chart_type == "weekday" else VkKeyboardColor.PRIMARY,
    )
    kb.add_button(
        "📊 Все графики",
        color=VkKeyboardColor.POSITIVE if chart_type == "all" else VkKeyboardColor.PRIMARY,
    )
    kb.add_line()
    for label, value in (
        ("🗓 Месяц", "month"),
        ("🗓 Квартал", "quarter"),
        ("🗓 Год", "year"),
        ("🗓 Всё время", "all"),
    ):
        kb.add_button(
            label,
            color=VkKeyboardColor.POSITIVE if period == value else VkKeyboardColor.SECONDARY,
        )
    kb.add_line()
    kb.add_button("⬅️ Меню", color=VkKeyboardColor.SECONDARY)
    return kb


def parse_chart_state(state):
    """Состояние вида chart_menu:<тип>:<период> -> (тип, период)."""
    parts = str(state).split(":")
    chart_type = parts[1] if len(parts) > 1 and parts[1] else "all"
    period = parts[2] if len(parts) > 2 and parts[2] else "month"
    return chart_type, period


def _clean_label(value):
    """Убирает эмодзи: их нет в шрифтах matplotlib."""
    cleaned = "".join(ch for ch in str(value or "") if ord(ch) < 0x2500).strip()
    return cleaned or "Прочее"


def _chart_color(color, index):
    if isinstance(color, str) and HEX_COLOR_RE.match(color.strip()):
        return color.strip()
    return CHART_COLORS[index % len(CHART_COLORS)]


def render_category_chart(payload, path):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    labels = [_clean_label(v) for v in payload.get("labels", [])]
    values = [float(v or 0) for v in payload.get("values", [])]
    colors = list(payload.get("colors", []))

    if not labels or not values:
        return False

    if len(labels) > 8:
        labels = labels[:8] + ["Прочее"]
        values = values[:8] + [sum(values[8:])]
        colors = colors[:8] + ["#94a3b8"]

    palette = [_chart_color(c, i) for i, c in enumerate(colors)]
    while len(palette) < len(labels):
        palette.append(CHART_COLORS[len(palette) % len(CHART_COLORS)])

    fig, ax = plt.subplots(figsize=(7, 4.6), dpi=120)
    ax.pie(
        values, labels=labels, autopct='%1.1f%%', startangle=90,
        colors=palette[:len(labels)], textprops={'fontsize': 9},
        wedgeprops={'linewidth': 1, 'edgecolor': 'white'},
    )
    ax.set_title("Расходы по категориям", fontsize=13, fontweight='bold')
    ax.axis('equal')
    fig.savefig(path, bbox_inches='tight', facecolor='white')
    plt.close(fig)
    return True


def render_monthly_chart(payload, path):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    labels = [_clean_label(v) for v in payload.get("labels", [])]
    income = [float(v or 0) for v in payload.get("income", [])]
    expense = [float(v or 0) for v in payload.get("expense", [])]

    if not labels:
        return False

    fig, ax = plt.subplots(figsize=(8, 4.2), dpi=120)
    x = list(range(len(labels)))
    ax.plot(x, income, marker='o', color='#10b981', linewidth=2.5, label='Доходы')
    ax.plot(x, expense, marker='o', color='#ef4444', linewidth=2.5, label='Расходы')
    ax.set_xticks(x)
    ax.set_xticklabels(labels, rotation=20, ha='right', fontsize=9)
    ax.grid(True, alpha=0.25)
    ax.legend()
    ax.set_title("Динамика доходов и расходов", fontsize=13, fontweight='bold')
    ax.margins(x=0.02)
    fig.tight_layout()
    fig.savefig(path, facecolor='white')
    plt.close(fig)
    return True


def render_weekday_chart(payload, path):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    labels = [_clean_label(v) for v in payload.get("labels", [])]
    values = [float(v or 0) for v in payload.get("values", [])]

    if not labels or not values:
        return False

    colors = ['#6366f1', '#6366f1', '#6366f1', '#6366f1',
              '#8b5cf6', '#ec4899', '#ec4899']

    fig, ax = plt.subplots(figsize=(8, 4.2), dpi=120)
    ax.bar(labels, values, color=colors[:len(labels)], edgecolor='white')
    ax.grid(True, axis='y', alpha=0.25)
    ax.set_title("Расходы по дням недели", fontsize=13, fontweight='bold')
    ax.set_ylabel("₽")
    fig.tight_layout()
    fig.savefig(path, facecolor='white')
    plt.close(fig)
    return True


RENDERERS = {
    "category": render_category_chart,
    "monthly": render_monthly_chart,
    "weekday": render_weekday_chart,
}


def render_chart(chart_type, payload, vk_id):
    """Строит PNG-файл графика и возвращает путь (или None)."""
    renderer = RENDERERS.get(chart_type)
    if not renderer:
        return None
    path = os.path.join(
        tempfile.gettempdir(),
        f"chart_{chart_type}_{vk_id}_{int(time.time() * 1000)}.png",
    )
    try:
        if not renderer(payload, path):
            return None
        return path
    except Exception:
        logger.exception("Не удалось построить график %s", chart_type)
        try:
            if os.path.exists(path):
                os.remove(path)
        except Exception:
            pass
        return None


def upload_photo(vk_user_id, path):
    """Загружает картинку в сообщения ВК и возвращает attachment."""
    try:
        upload_url = vk.photos.getMessagesUploadServer(peer_id=vk_user_id)["upload_url"]
        with open(path, "rb") as f:
            files = {"photo": ("chart.png", f, "image/png")}
            upload_resp = requests.post(upload_url, files=files, timeout=20).json()
        saved = vk.photos.saveMessagesPhoto(
            photo=upload_resp["photo"],
            server=upload_resp["server"],
            hash=upload_resp["hash"],
        )[0]
        return f"photo{saved['owner_id']}_{saved['id']}"
    except Exception:
        logger.exception("Не удалось загрузить фото для %s", vk_user_id)
        return None


def send_charts(vk_user_id, chart_type="all", period="month"):
    """Запрашивает аналитику с сайта и отправляет графики фотографиями."""
    resp = api_get("/api/analytics/", params={"vk_id": vk_user_id, "period": period})
    if resp is None:
        send(vk_user_id, "⚠️ Сервер недоступен.", keyboard=make_main_keyboard())
        return
    if resp.status_code == 404:
        send(vk_user_id, "🔗 Сначала привяжи аккаунт.", keyboard=make_main_keyboard())
        return
    if resp.status_code != 200:
        send(vk_user_id, "⚠️ Не удалось получить данные для графика.",
             keyboard=make_chart_keyboard(chart_type, period))
        return

    try:
        data = resp.json()
    except Exception:
        logger.exception("Некорректный ответ аналитики для %s", vk_user_id)
        send(vk_user_id, "⚠️ Не удалось получить данные для графика.",
             keyboard=make_chart_keyboard(chart_type, period))
        return

    period_label = PERIOD_LABELS.get(period, period)

    if not data.get("has_data"):
        send(
            vk_user_id,
            f"📭 За период «{period_label}» пока нет операций.\n"
            "Добавь доход или трату и попробуй снова.",
            keyboard=make_chart_keyboard(chart_type, period),
        )
        return

    chart_data = data.get("chart_data") or {}
    selected = []
    if chart_type in ("category", "all") and (chart_data.get("category") or {}).get("values"):
        selected.append(("category", chart_data["category"]))
    if chart_type in ("monthly", "all") and (chart_data.get("monthly") or {}).get("labels"):
        selected.append(("monthly", chart_data["monthly"]))
    if chart_type in ("weekday", "all") and (chart_data.get("weekday") or {}).get("values"):
        selected.append(("weekday", chart_data["weekday"]))

    if not selected:
        send(vk_user_id, f"📭 За период «{period_label}» нет данных для этого графика.",
             keyboard=make_chart_keyboard(chart_type, period))
        return

    paths = []
    try:
        for name, payload in selected:
            path = render_chart(name, payload, vk_user_id)
            if path:
                paths.append(path)

        attachments = []
        for path in paths:
            attachment = upload_photo(vk_user_id, path)
            if attachment:
                attachments.append(attachment)

        if not attachments:
            send(vk_user_id, "⚠️ Не удалось отправить график.",
                 keyboard=make_chart_keyboard(chart_type, period))
            return

        caption = (
            f"📊 Графики за период: {period_label}\n"
            f"📈 Доходы: {data.get('income', 0):.2f} ₽\n"
            f"📉 Расходы: {data.get('expenses', 0):.2f} ₽\n"
            f"💰 Баланс: {data.get('balance', 0):.2f} ₽"
        )
        send(
            vk_user_id,
            caption,
            keyboard=make_chart_keyboard(chart_type, period),
            attachment=",".join(attachments),
        )
    finally:
        for path in paths:
            try:
                os.remove(path)
            except Exception:
                pass


# ============================================================
# ДОБАВЛЕНИЕ ОПЕРАЦИЙ
# ============================================================
def handle_transaction_input(vk_user_id, text, transaction_type="expense"):
    """Разбирает «СУММА КАТЕГОРИЯ» и отправляет операцию на сайт.

    Возвращает True, если ввод обработан и состояние можно сбросить.
    """
    is_income = transaction_type == "income"
    example = "50000 зарплата" if is_income else "500 еда"
    parts = text.split(maxsplit=1)

    if len(parts) != 2:
        send(
            vk_user_id,
            f"❌ Формат: СУММА КАТЕГОРИЯ\nНапример: {example}",
            keyboard=make_cancel_inline(),
        )
        return False

    try:
        amount = Decimal(parts[0].replace(",", "."))
    except (InvalidOperation, ValueError):
        send(
            vk_user_id,
            f"❌ Сумма должна быть числом. Попробуй: {example}",
            keyboard=make_cancel_inline(),
        )
        return False

    if not amount.is_finite() or amount <= 0:
        send(vk_user_id, "❌ Сумма должна быть больше нуля.",
             keyboard=make_cancel_inline())
        return False

    amount = amount.quantize(Decimal("0.01"))
    category = parts[1].strip()

    resp = api_post("/api/add/", {
        "vk_id": vk_user_id,
        "amount": str(amount),
        "category": category,
        "type": transaction_type,
    })

    if resp is None:
        send(vk_user_id, "⚠️ Сервер недоступен.", keyboard=make_main_keyboard())
        return True

    if resp.status_code == 200:
        if is_income:
            send(vk_user_id, f"✅ Доход {amount:.2f} ₽ «{category}» добавлен.",
                 keyboard=make_main_keyboard())
        else:
            send(vk_user_id, f"✅ Расход {amount:.2f} ₽ «{category}» добавлен.",
                 keyboard=make_main_keyboard())
        return True

    try:
        err = resp.json().get("error") or "не удалось сохранить"
    except Exception:
        err = "не удалось сохранить"

    if resp.status_code in (401, 403, 404):
        send(vk_user_id, "🔗 Сначала привяжи аккаунт: /link КОД",
             keyboard=make_main_keyboard())
    else:
        send(vk_user_id, f"❌ {err}", keyboard=make_main_keyboard())
    return True


def delete_history(vk_user_id, count=50):
    try:
        history = vk.messages.getHistory(user_id=vk_user_id, count=count, rev=0)
        items = history.get("items", [])
        message_ids = [str(m["id"]) for m in items if m.get("out") == 1]
        if not message_ids:
            return 0
        vk.messages.delete(message_ids=",".join(message_ids), delete_for_all=1)
        return len(message_ids)
    except Exception:
        logger.exception("Не удалось удалить историю %s", vk_user_id)
        return -1


def handle_link_result(vk_id, resp):
    if resp is None:
        send(vk_id, "⚠️ Сервер недоступен.", keyboard=make_main_keyboard())
        return
    if resp.status_code == 200:
        send(vk_id, "✅ Аккаунт привязан! Аватар загружен из ВК.", keyboard=make_main_keyboard())
        return
    if resp.status_code == 409:
        send(
            vk_id,
            "ℹ️ Этот ВК уже привязан к аккаунту на сайте.\n"
            "Если нужно привязать другой аккаунт — сначала отвяжите ВК в профиле на сайте.",
            keyboard=make_main_keyboard()
        )
        return
    try:
        err = resp.json().get('error') or resp.json().get('detail') or 'Ошибка'
    except Exception:
        err = 'Ошибка'
    send(vk_id, f"❌ {err}", keyboard=make_main_keyboard())


ALREADY_LINKED_TEXT = (
    "ℹ️ Ты уже привязан к аккаунту на сайте.\n"
    "Если хочешь привязать другой аккаунт — сначала отвяжи ВК в профиле на сайте."
)


# ============================================================
# ОБРАБОТКА
# ============================================================
while True:
    try:
        for event in longpoll.listen():
            if event.type != VkBotEventType.MESSAGE_NEW:
                continue

            touch_heartbeat()

            vk_id = event.object.message["from_id"]
            text = event.object.message.get("text", "").strip()
            logger.info("[%s] %s", vk_id, text)

            if not text:
                continue

            low = text.lower()
            state = user_states.get(vk_id)

            # ---------- Отмена ----------
            if low in ("⬅️ отмена", "/cancel", "отмена"):
                user_states.pop(vk_id, None)
                send(vk_id, "Ок, отменил.", keyboard=make_main_keyboard())
                continue

            # ---------- Ждём трату / доход ----------
            if state in ("awaiting_expense", "awaiting_income"):
                transaction_type = "income" if state == "awaiting_income" else "expense"
                if handle_transaction_input(vk_id, text, transaction_type):
                    user_states.pop(vk_id, None)
                continue

            # ---------- Меню графиков ----------
            if isinstance(state, str) and state.startswith("chart_menu:"):
                chart_type, period = parse_chart_state(state)
                if low in ("⬅️ меню", "⬅️ назад", "/menu", "меню"):
                    user_states.pop(vk_id, None)
                    send(vk_id, "Главное меню 👇", keyboard=make_main_keyboard())
                    continue
                if low in CHART_TYPE_BUTTONS:
                    chart_type = CHART_TYPE_BUTTONS[low]
                    user_states[vk_id] = f"chart_menu:{chart_type}:{period}"
                    send_charts(vk_id, chart_type, period)
                    continue
                if low in PERIOD_BUTTONS:
                    period = PERIOD_BUTTONS[low]
                    user_states[vk_id] = f"chart_menu:{chart_type}:{period}"
                    send_charts(vk_id, chart_type, period)
                    continue
                # Неизвестная команда — выходим из меню графиков и обрабатываем как обычно
                user_states.pop(vk_id, None)

            # ---------- Ждём код привязки ----------
            if state == "awaiting_link_code":
                code = text.strip()
                avatar_url = get_vk_avatar_url(vk_id)
                resp = api_post("/api/link/", {
                    "vk_id": vk_id,
                    "code": code,
                    "avatar_url": avatar_url
                })
                user_states.pop(vk_id, None)
                handle_link_result(vk_id, resp)
                continue

            # ---------- /start и /help ----------
            if low in ("/start", "/help", "помощь", "начать", "ℹ️ помощь"):
                send(
                    vk_id,
                    "👋 Привет! Я бот для учёта бюджета.\n\n"
                    "💵 Доход — «💵 Добавить доход»\n"
                    "➕ Расход — «➕ Добавить трату»\n"
                    "📊 Графики с сайта — «📊 График»\n\n"
                    f"🌐 Сайт: {SITE_URL}\n\n"
                    "Выбери действие на клавиатуре ниже 👇",
                    keyboard=make_main_keyboard()
                )
                continue

            # ---------- Баланс ----------
            if low in ("💰 баланс", "/balance", "баланс"):
                resp = api_post("/api/balance/", {"vk_id": vk_id})
                if resp is None:
                    send(vk_id, "⚠️ Сервер недоступен.", keyboard=make_main_keyboard())
                elif resp.status_code == 200:
                    d = resp.json()
                    send(
                        vk_id,
                        f"💰 Баланс: {d['balance']:.2f} ₽\n"
                        f"📈 Доходы: {d['income']:.2f} ₽\n"
                        f"📉 Расходы: {d['expenses']:.2f} ₽",
                        keyboard=make_main_keyboard()
                    )
                else:
                    send(vk_id, "🔗 Сначала привяжи аккаунт.", keyboard=make_main_keyboard())
                continue

            # ---------- График ----------
            if low in ("📊 график", "/chart", "график"):
                if not is_vk_linked(vk_id):
                    send(vk_id, "🔗 Сначала привяжи аккаунт.", keyboard=make_main_keyboard())
                    continue
                user_states[vk_id] = "chart_menu:all:month"
                send_charts(vk_id, "all", "month")
                continue

            # ---------- Сайт ----------
            if low in ("🌐 сайт", "/site", "сайт"):
                send(
                    vk_id,
                    f"🌐 Открыть сайт:\n{SITE_URL}\n\n"
                    "Там графики, аналитика и управление бюджетом.",
                    keyboard=make_main_keyboard()
                )
                continue

            # ---------- Привязка: кнопка ----------
            if low in ("🔗 привязать вк", "/link", "привязать"):
                if is_vk_linked(vk_id):
                    send(vk_id, ALREADY_LINKED_TEXT, keyboard=make_main_keyboard())
                    continue
                user_states[vk_id] = "awaiting_link_code"
                send(
                    vk_id,
                    "🔗 Зайди на сайт → Профиль → Привязать ВК → получи код.\n"
                    "Потом отправь код сюда одним сообщением (без /link).",
                    keyboard=make_cancel_inline()
                )
                continue

            # ---------- Привязка: /link КОД ----------
            if low.startswith("/link "):
                if is_vk_linked(vk_id):
                    send(vk_id, ALREADY_LINKED_TEXT, keyboard=make_main_keyboard())
                    continue
                code = text[6:].strip()
                avatar_url = get_vk_avatar_url(vk_id)
                resp = api_post("/api/link/", {
                    "vk_id": vk_id,
                    "code": code,
                    "avatar_url": avatar_url
                })
                handle_link_result(vk_id, resp)
                continue

            # ---------- Добавить трату ----------
            if low in ("➕ добавить трату", "/add", "добавить", "добавить трату"):
                user_states[vk_id] = "awaiting_expense"
                send(
                    vk_id,
                    "➕ Напиши трату в формате:\n\n"
                    "   СУММА КАТЕГОРИЯ\n\n"
                    "Например: 500 еда",
                    keyboard=make_cancel_inline()
                )
                continue

            # ---------- Добавить доход ----------
            if low in ("💵 добавить доход", "/income", "добавить доход", "доход"):
                user_states[vk_id] = "awaiting_income"
                send(
                    vk_id,
                    "💵 Напиши доход в формате:\n\n"
                    "   СУММА КАТЕГОРИЯ\n\n"
                    "Например: 50000 зарплата",
                    keyboard=make_cancel_inline()
                )
                continue

            # ---------- Очистить чат ----------
            if low in ("🧹 очистить чат", "/clear", "очистить"):
                send(vk_id, "🧹 Удаляю сообщения...", keyboard=make_main_keyboard())
                deleted = delete_history(vk_id, count=50)
                if deleted > 0:
                    send(vk_id, f"✅ Удалено: {deleted}", keyboard=make_main_keyboard())
                elif deleted == 0:
                    send(vk_id, "🤷 Нечего удалять.", keyboard=make_main_keyboard())
                else:
                    send(vk_id, "⚠️ Не удалось удалить.", keyboard=make_main_keyboard())
                continue

            # ---------- Неизвестная команда ----------
            send(vk_id, "❓ Не понял. Используй кнопки ниже 👇", keyboard=make_main_keyboard())

    except Exception:
        logger.exception("Ошибка соединения с VK. Переподключение через 30 секунд...")
        time.sleep(30)