from app.application import create_application


def main() -> None:
    app = create_application()
    print("=" * 58)
    print("TAP HOA MMO BOT DANG CHAY")
    print("Mo Telegram va gui /start")
    print("Nhan Ctrl + C de dung bot")
    print("=" * 58)
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
