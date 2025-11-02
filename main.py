# main.py — FINAL SYNC (бот + веб + waitress)
from __future__ import annotations

import os
import threading
import asyncio
import logging
import signal
from contextlib import suppress
from dotenv import load_dotenv

# aiogram
from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand

# локальные модули
import bot as tgbot
import webapp

# ====================== ENV / LOGGING ======================
load_dotenv()

HOST = os.getenv("WEBAPP_HOST", "0.0.0.0")
PORT = int(os.getenv("WEBAPP_PORT", "8080"))
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="[%(asctime)s] %(levelname)s: %(message)s",
)

# =================== МОСТ МЕЖДУ БОТОМ И ВЕБОМ ===================
if hasattr(webapp, "notify_order_update_from_bot"):
    tgbot.ORDER_STATUS_HOOK = webapp.notify_order_update_from_bot
    logging.info("Hook: tgbot.ORDER_STATUS_HOOK ← webapp.notify_order_update_from_bot")
else:
    logging.warning("Hook: в webapp нет notify_order_update_from_bot — пропущено")

# =================== ЗАПУСК FLASK (БЛОКИРУЮЩИЙ) ===================
def run_web_blocking() -> None:
    """Запускает Flask-приложение (waitress → fallback dev)."""
    from webapp import app
    try:
        from waitress import serve
        logging.info(f"🌐 Flask (waitress) → http://{HOST}:{PORT}")
        serve(app, host=HOST, port=PORT, threads=8, ident=None)
    except Exception as e:
        logging.warning(f"Waitress недоступен ({e!r}), запускаем dev-сервер Flask")
        logging.info(f"🌐 Flask (dev) → http://{HOST}:{PORT}")
        app.run(host=HOST, port=PORT, debug=False, threaded=True)

# =================== ЗАПУСК БОТА (АСИНХРОННЫЙ) ===================
async def run_bot() -> None:
    """Создаёт и запускает aiogram-бота с подключёнными роутерами."""
    bot = Bot(token=tgbot.TOKEN)
    dp = Dispatcher()

    # Подключаем стандартные роутеры
    if hasattr(tgbot, "r_contact"):
        dp.include_router(tgbot.r_contact)
    else:
        logging.warning("Router: r_contact не найден в bot.py")

    if hasattr(tgbot, "r"):
        dp.include_router(tgbot.r)
    else:
        logging.warning("Router: r не найден в bot.py")

    # Очистка вебхука и установка команд
    await bot.delete_webhook(drop_pending_updates=True)
    try:
        await bot.set_my_commands([
            BotCommand(command="start", description="Начать"),
            BotCommand(command="status", description="Статус заказа"),
            BotCommand(command="orders", description="Мои заказы"),
            BotCommand(command="orders_clear", description="Очистить историю"),
            BotCommand(command="support", description="Поддержка"),
            BotCommand(command="web", description="Открыть веб-витрину"),
        ])
    except Exception as e:
        logging.warning(f"set_my_commands: {e!r}")

    # Прокинем контекст в webapp
    loop = asyncio.get_running_loop()
    if hasattr(webapp, "set_bot"):
        try:
            webapp.set_bot(
                bot=bot,
                loop=loop,
                admins=getattr(tgbot, "ADMIN_IDS", []),
            )
            logging.info("WebApp context: bot и loop успешно переданы")
        except Exception as e:
            logging.warning(f"webapp.set_bot failed: {e!r}")
    else:
        logging.info("webapp.set_bot не найден — пропускаем")

    # Грейсфул-останов
    stop_event = asyncio.Event()
    def _stop(*_):
        if not stop_event.is_set():
            logging.info("⏹ Получен сигнал остановки, завершаем...")
            stop_event.set()

    for s in ("SIGINT", "SIGTERM"):
        try:
            if hasattr(signal, s):
                loop.add_signal_handler(getattr(signal, s), _stop)
        except (NotImplementedError, RuntimeError):
            pass

    # Запуск поллинга
    allowed = dp.resolve_used_update_types()
    logging.info(f"Allowed updates: {sorted(allowed)}")

    polling_task = asyncio.create_task(dp.start_polling(bot, allowed_updates=allowed))
    waiter = asyncio.create_task(stop_event.wait())

    try:
        await asyncio.wait({polling_task, waiter}, return_when=asyncio.FIRST_COMPLETED)
    except KeyboardInterrupt:
        _stop()

    # Завершаем поллинг
    if not polling_task.done():
        polling_task.cancel()
        with suppress(asyncio.CancelledError):
            await polling_task

    # Закрываем сессию
    with suppress(Exception):
        await bot.session.close()

    logging.info("✅ Бот остановлен корректно")

# =================== ОБЩИЙ ENTRYPOINT ===================
def main() -> None:
    # Flask в отдельном потоке
    threading.Thread(target=run_web_blocking, name="flask-thread", daemon=True).start()

    # Aiogram в основном потоке
    try:
        asyncio.run(run_bot())
    except KeyboardInterrupt:
        logging.info("⏹ Остановка по KeyboardInterrupt")
    except Exception as e:
        logging.exception(f"run_bot crashed: {e!r}")

logging.getLogger("waitress").setLevel(logging.ERROR)

if __name__ == "__main__":
    main()
