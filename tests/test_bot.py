import asyncio
from datetime import datetime, timezone
from io import BytesIO

from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.methods import SendDocument, SendMessage
from aiogram.types import Chat, Document, ForceReply, Message, Update, User
from PIL import Image
import pytest

from marine_route import bot as service
from marine_route.editing import edit_ports, new_route
from marine_route.model import RouteError
from marine_route.ports import Catalog
from marine_route.storage import Storage


def test_storage_persistence_and_owner_scoping(tmp_path):
    database = tmp_path / "test.sqlite"
    first = Storage(database)
    spec = new_route(("CNSGH", "KRPUS", "RUVVO", "CNSGH"))
    first.set_draft(42, spec)
    first.set_logo(42, b"image")
    saved = first.save(42, "Asia Service")
    reopened = Storage(database)
    assert reopened.draft(42).name == "Asia Service"
    assert reopened.get(42, saved).codes == spec.codes
    assert reopened.logo(42) == b"image"
    assert reopened.save(42, "ASIA SERVICE") == saved
    assert reopened.list_routes(56) == []
    assert reopened.logo(56) is None
    with pytest.raises(RouteError, match="не найден"):
        reopened.get(56, saved)
    with pytest.raises(RouteError, match="не найден"):
        reopened.delete(56, saved)
    reopened.delete(42, saved)
    assert reopened.list_routes(42) == []


def test_stop_editing_tracks_shared_turnaround():
    initial = new_route(("CNSGH", "KRPUS", "RUVVO", "CNSGH"))
    added = edit_ports(initial, "add", 2, "JPTYO")
    assert added.codes[1] == "JPTYO" and added.split == 4
    moved = edit_ports(added, "move", 4, 2)
    assert moved.codes[1] == "RUVVO" and moved.split == 2
    removed = edit_ports(moved, "remove", 2)
    assert "RUVVO" not in removed.codes and removed.split is None
    with pytest.raises(RouteError, match="два раза"):
        edit_ports(initial, "add", 3, "KRPUS")


def test_access_requires_explicit_ids():
    assert service.allowed_ids("12, 42\n12") == {12, 42}
    for bad in ("", "0", "abc", "-5", "42;43"):
        with pytest.raises(RouteError):
            service.allowed_ids(bad)


class TelegramStub(BaseSession):
    def __init__(self):
        super().__init__()
        self.outbox = []

    async def close(self):
        pass

    async def make_request(self, bot, method, timeout=None):
        self.outbox.append(method)
        return True

    async def stream_content(self, url, **kwargs):
        for data in ():
            yield data


@pytest.mark.parametrize("public", [False, True])
def test_dispatcher_routes_commands_without_a_live_token(tmp_path, monkeypatch, public):
    class EngineStub:
        catalog = Catalog()
        mask = None

        def calculate(self, spec):
            return spec

    monkeypatch.setattr(service, "render", lambda routes, mask, fmt, logo: fmt.encode())
    logo = BytesIO()
    Image.new("RGBA", (16, 8), (0, 0, 0, 80)).save(logo, "PNG")

    async def download(self, attachment, *, destination, timeout):
        destination.write(logo.getvalue())

    monkeypatch.setattr(Bot, "download", download)

    async def run():
        database = Storage(tmp_path / "dispatcher.sqlite")
        dispatcher = Dispatcher()
        dispatcher.include_router(service.make_router(EngineStub(), database, {42}, public))
        session = TelegramStub()
        bot = Bot("123456:offline-test", session=session)

        async def send(user, text, update_id, **kwargs):
            message = Message(message_id=update_id, date=datetime.now(timezone.utc), text=text,
                              chat=Chat(id=user, type="private"),
                              from_user=User(id=user, is_bot=False, first_name="Offline"), **kwargs)
            await dispatcher.feed_update(bot, Update(update_id=update_id, message=message))

        await send(43, "Shanghai-Pusan", 1)
        if public:
            assert isinstance(session.outbox[-1], SendDocument)
            assert database.draft(43).codes == ("CNSGH", "KRPUS")
        else:
            assert isinstance(session.outbox[-1], SendMessage) and "43" in session.outbox[-1].text
        await send(42, "Shanghai-Pusan-Vladivostok-Shanghai", 2)
        assert isinstance(session.outbox[-1], SendDocument)
        assert database.draft(42).split == 3
        await send(42, "/save Asia", 3)
        saved = database.list_routes(42)[0][0]
        await send(42, "/add 2 Xingang/Tianjin", 4)
        assert database.draft(42).codes[1] == "CNTXG"
        await send(42, "/style #224466 3.2 #446688", 5)
        assert database.draft(42).width == 3.2
        await send(42, "/export svg", 6)
        assert session.outbox[-1].document.filename.endswith(".svg")
        await send(42, f"/open {saved}", 7)
        assert database.draft(42).codes[1] == "KRPUS"
        await send(42, f"/map {saved} pdf", 8)
        assert session.outbox[-1].document.filename.endswith(".pdf")
        await send(42, "/terminal 3 Соллерс", 9)
        assert database.draft(42).codes[2] == "RUVVO:SOLLERS"
        await send(42, "/terminal 3 off", 10)
        assert database.draft(42).codes[2] == "RUVVO"
        await send(42, "/inset on", 11)
        assert database.draft(42).inset and isinstance(session.outbox[-1], SendDocument)
        await send(42, "/save Asia detail", 12)
        inset_route = database.list_routes(42)[0][0]
        assert database.get(42, inset_route).inset
        await send(42, "/inset off", 13)
        assert not database.draft(42).inset
        await send(42, "/logo", 14)
        assert isinstance(session.outbox[-1].reply_markup, ForceReply)
        prompt = Message(message_id=100, date=datetime.now(timezone.utc),
                         chat=Chat(id=42, type="private"), text=service.LOGO_PROMPT,
                         from_user=User(id=bot.id, is_bot=True, first_name="Bot"))
        upload = Document(file_id="file", file_unique_id="unique", file_size=len(logo.getvalue()))
        await send(42, None, 15, document=upload, reply_to_message=prompt)
        assert database.logo(42).startswith(b"\x89PNG")
        await send(42, None, 16, document=upload, caption="/logo")
        assert "Логотип сохранён" in session.outbox[-1].text
        await send(42, "/clearlogo", 17)
        assert database.logo(42) is None
        await bot.session.close()

    asyncio.run(run())
