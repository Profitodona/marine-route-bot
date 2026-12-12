import asyncio
from dataclasses import replace
from io import BytesIO
import logging
import os
from pathlib import Path
import re
from weakref import WeakValueDictionary

from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.enums import ChatAction, ChatType
from aiogram.filters import Command, CommandObject
from aiogram.types import BotCommand, BufferedInputFile, ForceReply, Message
from dotenv import load_dotenv

from .editing import edit_ports, new_route
from .model import COLORS, DEFAULT_RETURN, RETURN_COLORS, RouteError
from .render import FORMATS, render, sanitize_logo
from .routing import RoutingEngine
from .storage import Storage

LOG = logging.getLogger(__name__)
LOGO_PROMPT = "Ответьте на это сообщение, прикрепив логотип как PNG/JPEG до 5 МБ."
HELP = """Отправьте порты через дефис, запятую или стрелку.
Shanghai-Pusan-Vladivostok-Shanghai
Название прибрежного города тоже подходит. Shanghai → Xingang/Tianjin → Pusan
Терминал можно уточнить в скобках. Pusan → Владивосток (ВМТП) → Shanghai

/show — показать текущий маршрут
/add 2 Busan — вставить порт в позицию 2
/remove 2 — удалить порт
/move 3 2 — переместить порт
/split 3 — выбрать порт разворота
/split off — оставить один участок в легенде
/terminal 3 Соллерс — уточнить терминал остановки 3
/terminal 3 off — вернуть общую подпись порта
/style #142E57 2.2 #607D88 — основной цвет, толщина, цвет возврата
/inset on — показать мини-карту близких портов при наличии свободного места
/inset off — убрать мини-карту
/export png — экспорт текущего маршрута (png, svg, pdf)
/save Pacific Service — сохранить маршрут по имени
/list — номера сохранённых маршрутов
/open 1 — открыть маршрут для редактирования
/map 1 2 pdf — вывести несколько сохранённых маршрутов на одну карту
/delete 1 — удалить сохранённый маршрут
/logo — загрузить логотип. Можно прислать изображение сразу с подписью /logo
/clearlogo — убрать логотип

Карты предназначены для презентаций и коммерческих материалов."""


def allowed_ids(value: str) -> frozenset[int]:
    ids = frozenset(integer(item) for item in re.split(r"[,\s]+", value.strip()) if item)
    if not ids:
        raise RouteError("Укажите хотя бы один Telegram ID в ALLOWED_TELEGRAM_IDS.")
    return ids


def integer(value: str) -> int:
    if not re.fullmatch(r"[0-9]{1,16}", value) or int(value) < 1:
        raise RouteError("Введите положительное целое число.")
    return int(value)


def arguments(command: CommandObject) -> str:
    return (command.args or "").strip()


class PrivateAccess(BaseMiddleware):
    def __init__(self, users: frozenset[int], public: bool = False):
        self.users = users
        self.public = public
        self.locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()

    async def __call__(self, handler, event: Message, data):
        if event.chat.type != ChatType.PRIVATE or not event.from_user:
            return
        owner = event.from_user.id
        if not self.public and owner not in self.users:
            await event.answer(f"Доступ ограничен. Ваш Telegram ID: {owner}.")
            return
        lock = self.locks.get(owner)
        if lock is None:
            self.locks[owner] = lock = asyncio.Lock()
        async with lock:
            try:
                await handler(event, {**data, "owner": owner})
            except RouteError as exc:
                await event.answer(str(exc))


def make_router(engine: RoutingEngine, store: Storage, users: frozenset[int], public: bool = False) -> Router:
    router = Router()
    router.message.outer_middleware(PrivateAccess(users, public))
    rendering = asyncio.Lock()

    def build(specs, fmt, logo):
        return render(tuple(engine.calculate(spec) for spec in specs), engine.mask, fmt, logo)

    async def map_file(message, owner, specs, fmt):
        if fmt not in FORMATS:
            raise RouteError("Выберите формат PNG, SVG или PDF.")
        async with rendering:
            await message.bot.send_chat_action(message.chat.id, ChatAction.UPLOAD_DOCUMENT)
            return await asyncio.to_thread(build, specs, fmt, store.logo(owner))

    async def send_map(message, owner, specs, fmt):
        data = await map_file(message, owner, specs, fmt)
        await message.answer_document(BufferedInputFile(data, f"marine-route.{fmt}"))

    def describe(spec):
        lines = []
        for i, code in enumerate(spec.codes, 1):
            port = engine.catalog.ports.get(code)
            name = f"{port.name} ({code})" if port else code
            lines.append(f"{i}. {name}" + (" · разворот" if i == spec.split else ""))
        return "\n".join(lines)

    @router.message(Command("start", "help"))
    async def help_command(message: Message):
        await message.answer(HELP)

    @router.message(Command("show"))
    async def show(message: Message, owner: int):
        spec = store.draft(owner)
        await message.answer(f"{spec.name}\n{describe(spec)}")

    @router.message(Command("save"))
    async def save(message: Message, command: CommandObject, owner: int):
        if not arguments(command):
            raise RouteError("Укажите название. Пример /save Pacific Service")
        route_id = store.save(owner, arguments(command))
        await message.answer(f"Сохранён маршрут №{route_id}. Открыть /open {route_id}")

    @router.message(Command("list"))
    async def listing(message: Message, command: CommandObject, owner: int):
        page = integer(arguments(command) or "1")
        if page > 1_000_000:
            raise RouteError("Номер страницы слишком большой.")
        rows = store.list_routes(owner, page)
        answer = "\n".join(f"{route_id}. {spec.name}  ·  /open {route_id}"
                           for route_id, spec in rows)
        if len(rows) == 20:
            answer += f"\nСледующая страница /list {page + 1}"
        await message.answer(answer or "На этой странице сохранённых маршрутов нет.")

    @router.message(Command("open"))
    async def open_route(message: Message, command: CommandObject, owner: int):
        spec = store.get(owner, integer(arguments(command)))
        store.set_draft(owner, spec)
        await message.answer(f"{spec.name}\n{describe(spec)}\nКарта /export png")

    @router.message(Command("delete"))
    async def delete_route(message: Message, command: CommandObject, owner: int):
        route_id = integer(arguments(command))
        store.delete(owner, route_id)
        await message.answer(f"Сохранённый маршрут №{route_id} удалён.")

    @router.message(Command("add", "remove", "move"))
    async def edit(message: Message, command: CommandObject, owner: int):
        verb = command.command.casefold()
        parts = arguments(command).split(maxsplit=1)
        if not parts or (len(parts) == 2) != (verb in ("add", "move")):
            raise RouteError("Укажите позиции и порт. Примеры /add 2 Busan, /remove 2, /move 3 2")
        value = None
        if verb == "add":
            value = engine.catalog.resolve(parts[1]).code
        if verb == "move":
            value = integer(parts[1])
        spec = edit_ports(store.draft(owner), verb, integer(parts[0]), value)
        store.set_draft(owner, spec)
        await message.answer(f"{describe(spec)}\nКарта /export png")

    @router.message(Command("split"))
    async def split_route(message: Message, command: CommandObject, owner: int):
        raw = arguments(command).casefold()
        pivot = None if raw in ("off", "0") else integer(raw)
        spec = replace(store.draft(owner), split=pivot)
        store.set_draft(owner, spec)
        await message.answer(f"{describe(spec)}\nКарта /export png")

    @router.message(Command("terminal"))
    async def terminal(message: Message, command: CommandObject, owner: int):
        parts = arguments(command).split(maxsplit=1)
        if len(parts) != 2:
            raise RouteError("Укажите номер остановки и терминал. Пример /terminal 3 ВМТП")
        spec = store.draft(owner)
        position = integer(parts[0]) - 1
        if position >= len(spec.codes):
            raise RouteError(f"Маршрут содержит {len(spec.codes)} остановок.")
        port = engine.catalog.resolve(spec.codes[position])
        parent = port.parent_code or port.code
        if parts[1].casefold() == "off":
            code = parent
        else:
            chosen = engine.catalog.resolve(f"{parent} {parts[1]}")
            code = chosen.code
        codes = (*spec.codes[:position], code, *spec.codes[position + 1:])
        if spec.codes[0] == spec.codes[-1] and position in (0, len(codes) - 1):
            codes = (code, *codes[1:-1], code)
        updated = replace(spec, codes=codes)
        store.set_draft(owner, updated)
        await message.answer(f"{describe(updated)}\nКарта /export png")

    @router.message(Command("style"))
    async def style(message: Message, command: CommandObject, owner: int):
        parts = arguments(command).split()
        if len(parts) not in (2, 3):
            raise RouteError("Укажите цвет и толщину. Пример /style #142E57 2.2 #607D88")
        try:
            width = float(parts[1].replace(",", "."))
        except ValueError as exc:
            raise RouteError("Введите толщину числом от 0.6 до 6.") from exc
        spec = store.draft(owner)
        updated = replace(spec, color=parts[0], width=width,
                          return_color=parts[2] if len(parts) == 3 else spec.return_color)
        store.set_draft(owner, updated)
        await message.answer("Оформление обновлено. Карта /export png")

    @router.message(Command("export"))
    async def export(message: Message, command: CommandObject, owner: int):
        await send_map(message, owner, (store.draft(owner),), arguments(command).lower() or "png")

    @router.message(Command("inset"))
    async def inset(message: Message, command: CommandObject, owner: int):
        mode = arguments(command).casefold()
        if mode not in ("on", "off"):
            raise RouteError("Укажите /inset on или /inset off.")
        spec = replace(store.draft(owner), inset=(mode == "on"))
        store.set_draft(owner, spec)
        await send_map(message, owner, (spec,), "png")

    @router.message(Command("map"))
    async def overlay(message: Message, command: CommandObject, owner: int):
        parts = arguments(command).lower().split()
        fmt = parts.pop() if parts and parts[-1] in FORMATS else "png"
        ids = tuple(dict.fromkeys(integer(part) for part in parts))
        if not 1 <= len(ids) <= len(COLORS):
            raise RouteError("Укажите от 1 до 6 номеров. Пример /map 1 2 pdf")
        specs = []
        for i, route_id in enumerate(ids):
            spec = store.get(owner, route_id)
            if i and spec.color == COLORS[0]:
                spec = replace(spec, color=COLORS[i], return_color=(
                    RETURN_COLORS[i] if spec.return_color == DEFAULT_RETURN else spec.return_color))
            specs.append(spec)
        await send_map(message, owner, tuple(specs), fmt)

    @router.message(Command("clearlogo"))
    async def clearlogo(message: Message, owner: int):
        store.set_logo(owner, None)
        await message.answer("Логотип удалён.")

    @router.message(Command("logo"))
    @router.message((F.document | F.photo) & (F.reply_to_message.text == LOGO_PROMPT))
    async def logo(message: Message, owner: int):
        attachment = message.document or (message.photo[-1] if message.photo else None)
        if attachment is None:
            await message.answer(LOGO_PROMPT, reply_markup=ForceReply(input_field_placeholder="Прикрепите логотип"))
            return
        reply = message.reply_to_message
        if reply is not None and reply.text == LOGO_PROMPT and (
                reply.from_user is None or reply.from_user.id != message.bot.id):
            return
        if attachment.file_size is None or attachment.file_size > 5_000_000:
            raise RouteError("Размер логотипа превышает 5 МБ или неизвестен.")
        output = BytesIO()
        await message.bot.download(attachment, destination=output, timeout=30)
        store.set_logo(owner, await asyncio.to_thread(sanitize_logo, output.getvalue()))
        await message.answer("Логотип сохранён и будет добавлен к следующим картам.")

    @router.message(Command("route"))
    @router.message(F.text & ~F.text.startswith("/"))
    async def new(message: Message, owner: int, command: CommandObject | None = None):
        sequence = arguments(command) if command else message.text
        spec = new_route(engine.catalog.sequence(sequence))
        data = await map_file(message, owner, (spec,), "png")
        store.set_draft(owner, spec)
        await message.answer_document(BufferedInputFile(data, "marine-route.png"),
                                      caption="Текущий маршрут создан. Доступные команды /help")

    @router.message(F.text)
    async def unrecognized(message: Message):
        await message.answer("Список команд /help")

    return router


async def main():
    load_dotenv()
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise RouteError("Укажите BOT_TOKEN в .env.")
    public = os.environ.get("PUBLIC_ACCESS", "false").strip().casefold() == "true"
    users = frozenset() if public else allowed_ids(os.environ.get("ALLOWED_TELEGRAM_IDS", ""))
    engine = RoutingEngine()
    store = Storage(Path(os.environ.get("DATABASE_PATH", "state/routes.sqlite3")))
    dispatcher = Dispatcher()
    dispatcher.include_router(make_router(engine, store, users, public))
    async with Bot(token) as bot:
        await bot.delete_webhook(drop_pending_updates=False)
        await bot.set_my_commands([
            BotCommand(command="help", description="Команды и пример маршрута"),
            BotCommand(command="show", description="Текущий маршрут"),
            BotCommand(command="list", description="Сохранённые маршруты"),
            BotCommand(command="export", description="Экспорт карты"),
            BotCommand(command="logo", description="Загрузить логотип для карт"),
            BotCommand(command="inset", description="Мини-карта близких портов"),
            BotCommand(command="terminal", description="Уточнить терминал остановки"),
        ])
        await dispatcher.start_polling(bot, allowed_updates=dispatcher.resolve_used_update_types(),
                                       tasks_concurrency_limit=12, close_bot_session=False)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        asyncio.run(main())
    except RouteError as error:
        raise SystemExit(str(error)) from error
