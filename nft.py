            await bot.delete_message(BACKUP_CHAT, old)
    except Exception as e:
        print("Zaxira xatosi:", e)


async def backup_loop(bot):
    while True:
        await asyncio.sleep(120)
        await backup(bot)


async def main():
    global BOT_NAME
    bot = Bot(read_token(), default=DefaultBotProperties(parse_mode="HTML"))
    bot.session.middleware(lang_middleware)
    await bot.set_my_commands(commands("uz"))
    BOT_NAME = (await bot.get_me()).username
    print(f"Bot ishlayapti: @{BOT_NAME}")
    await start_health_server()
    asyncio.create_task(timer(bot))
    await backup(bot)
    saver = asyncio.create_task(backup_loop(bot))
    await dp.start_polling(
        bot,
        allowed_updates=[
            "message", "channel_post", "chat_join_request", "callback_query", "chat_member",
            "message_reaction", "message_reaction_count", "pre_checkout_query"
        ],
        close_bot_session=False
    )
    # to'xtashdan oldin oxirgi zaxira
    saver.cancel()
    await backup(bot)
    await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
