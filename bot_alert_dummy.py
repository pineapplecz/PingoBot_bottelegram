from telegram.ext import ApplicationBuilder
import asyncio

TOKEN = "8484279072:AAHtYAQawBFRIrXidjB7X7FDZl4ayKIEQI0"

async def main():
    app = ApplicationBuilder().token(TOKEN).build()
    await app.initialize()
    await app.bot.send_message(
        chat_id=6463124311,
        text="hoi fakhry"
    )
    await app.shutdown()

if __name__ == "__main__":
    asyncio.run(main())
