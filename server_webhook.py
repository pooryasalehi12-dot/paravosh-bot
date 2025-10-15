import os
import asyncio
from datetime import datetime
from fastapi import FastAPI, Request
from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, Update
from aiogram.fsm.state import StatesGroup, State
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.filters import StateFilter
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker, declarative_base, mapped_column, Mapped
from sqlalchemy import select, update
from openai import OpenAI

# ====== تنظیمات محیطی (Render از این‌ها استفاده می‌کند)
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "توکن‌ربات‌تلگرام‌تو")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "-کلید-واقعی-اینجا")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "super-secret-path")  # هر رشته تصادفی
BASE_URL = os.getenv("BASE_URL", "")  # مثلا https://paravash-bot.onrender.com

MODEL_NAME = os.getenv("MODEL_NAME", "gpt-4o-mini")

client = OpenAI(api_key=OPENAI_API_KEY)

# ====== دیتابیس (SQLite رایگان؛ برای پایداری بلندمدت می‌تونی بعداً Neon/Supabase بدی)
DATABASE_URL = "sqlite+aiosqlite:///paravash_users.db"
engine = create_async_engine(DATABASE_URL, echo=False)
SessionLocal = sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
Base = declarative_base()

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(unique=True)
    name: Mapped[str] = mapped_column(nullable=True)
    last_topic: Mapped[str] = mapped_column(nullable=True)
    phone: Mapped[str] = mapped_column(nullable=True)
    last_seen: Mapped[str] = mapped_column(default=lambda: datetime.now().isoformat())

async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

# ====== FSM
class CampaignFlow(StatesGroup):
    brand = State()
    category = State()
    goal = State()
    audience = State()
    budget = State()
    geo = State()
    channels = State()
    message = State()
    constraints = State()
    contact = State()

# ====== Bot/Dispatcher
bot = Bot(token=TELEGRAM_BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

# ====== توابع DB
async def get_user(chat_id: int):
    async with SessionLocal() as session:
        r = await session.execute(select(User).where(User.chat_id == chat_id))
        return r.scalar_one_or_none()

async def save_or_update_user(chat_id: int, name: str, last_topic: str = None, phone: str = None):
    async with SessionLocal() as session:
        r = await session.execute(select(User).where(User.chat_id == chat_id))
        existing = r.scalar_one_or_none()
        if existing:
            await session.execute(
                update(User)
                .where(User.chat_id == chat_id)
                .values(
                    last_topic=last_topic or existing.last_topic,
                    phone=phone or existing.phone,
                    last_seen=datetime.now().isoformat()
                )
            )
        else:
            session.add(User(chat_id=chat_id, name=name, last_topic=last_topic, phone=phone))
        await session.commit()

# ====== کیبورد
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton
main_keyboard = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="🎯 تولید سناریو تبلیغاتی")]],
    resize_keyboard=True
)

# ====== پاسخ چت آزاد
def chatgpt_response(prompt: str, username: str) -> str:
    completion = client.chat.completions.create(
        model=MODEL_NAME,
        messages=[
            {"role": "system", "content": f"تو یک دستیار مودب و دوستانه به نام «دستیار پراوش» هستی. نام کاربر {username} است. به فارسی طبیعی پاسخ بده."},
            {"role": "user", "content": prompt}
        ],
        temperature=0.8,
        max_tokens=800
    )
    return completion.choices[0].message.content.strip()

# ====== تولید سناریو
def generate_campaign_plan(data: dict, username: str) -> str:
    prompt = f"""
    تو «دستیار پراوش» هستی و باید برای {username} بر اساس اطلاعات زیر، یک سناریوی تبلیغاتی حرفه‌ای طراحی کنی.
    اطلاعات برند:
    {data}
    لحن پاسخ: مودبانه، خودمونی و کاربردی. از اسم {username} استفاده کن، هیچ سن یا داده فرضی نگو.
    خروجی: پرسونای مخاطب (بدون سن)، پیام کلیدی، ایده خلاق، ترکیب رسانه‌ها و درصد بودجه،
    محتوای پیشنهادی هر رسانه، تایم‌لاین ۴ هفته‌ای، KPI و گام بعدی.
    """
    completion = client.chat.completions.create(
        model=MODEL_NAME,
        messages=[
            {"role": "system", "content": "You are a friendly advertising strategist for Paravash agency."},
            {"role": "user", "content": prompt}
        ],
        temperature=0.9,
        max_tokens=1100
    )
    return completion.choices[0].message.content.strip()

# ====== هندلر «حالت آزاد» (قبل از دکمه)
@dp.message(StateFilter(None), F.text)
async def general_chat(msg: Message, state: FSMContext):
    text = msg.text.strip()
    username = msg.from_user.first_name or "دوست من"
    user = await get_user(msg.chat.id)

    if text == "🎯 تولید سناریو تبلیغاتی":
        await msg.answer(f"خیلی هم عالی {username}! 😎 بریم سراغ طراحی کمپین.\nاول بگو اسم برند یا کسب‌وکارت چیه؟")
        await state.set_state(CampaignFlow.brand)
        return

    answer = chatgpt_response(text, username)
    if not user:
        await save_or_update_user(msg.chat.id, username)
    await msg.answer(answer, reply_markup=main_keyboard)

# ====== فلو طراحی کمپین
@dp.message(CampaignFlow.brand)
async def q_category(msg: Message, state: FSMContext):
    await state.update_data(brand=msg.text)
    await msg.answer("چه حوزه‌ای فعاله برندت؟ (مثلاً پوشاک، خوراکی، آموزش...)")
    await state.set_state(CampaignFlow.category)

@dp.message(CampaignFlow.category)
async def q_goal(msg: Message, state: FSMContext):
    await state.update_data(category=msg.text)
    await msg.answer("هدف کمپین چیه؟ (افزایش فروش، معرفی محصول جدید، آگاهی از برند)")
    await state.set_state(CampaignFlow.goal)

@dp.message(CampaignFlow.goal)
async def q_audience(msg: Message, state: FSMContext):
    await state.update_data(goal=msg.text)
    await msg.answer("مخاطب هدفت کیه؟ (مثلاً خانم‌های علاقه‌مند به مد، صاحبان کسب‌وکار کوچک...)")
    await state.set_state(CampaignFlow.audience)

@dp.message(CampaignFlow.audience)
async def q_budget(msg: Message, state: FSMContext):
    await state.update_data(audience=msg.text)
    await msg.answer("بودجه تقریبی کمپین؟ 💰 (مثلاً ۵ میلیون تومن برای یک ماه)")
    await state.set_state(CampaignFlow.budget)

@dp.message(CampaignFlow.budget)
async def q_geo(msg: Message, state: FSMContext):
    await state.update_data(budget=msg.text)
    await msg.answer("در چه شهر/منطقه‌ای فعالیت داری؟ 📍")
    await state.set_state(CampaignFlow.geo)

@dp.message(CampaignFlow.geo)
async def q_channels(msg: Message, state: FSMContext):
    await state.update_data(geo=msg.text)
    await msg.answer("کانال‌های مدنظر؟ (اینستاگرام، گوگل‌ادز، اینفلوئنسر...)")
    await state.set_state(CampaignFlow.channels)

@dp.message(CampaignFlow.channels)
async def q_message(msg: Message, state: FSMContext):
    await state.update_data(channels=msg.text)
    await msg.answer("پیام کلیدی برندت چیه؟ 💬 (مثلاً کیفیت بالا یا خدمات سریع)")
    await state.set_state(CampaignFlow.message)

@dp.message(CampaignFlow.message)
async def q_constraints(msg: Message, state: FSMContext):
    await state.update_data(message=msg.text)
    await msg.answer("محدودیت یا الزام خاصی داری؟ (زمان، فصل، بودجه سقف‌دار یا قوانین برند)")
    await state.set_state(CampaignFlow.constraints)

@dp.message(CampaignFlow.constraints)
async def finish_campaign(msg: Message, state: FSMContext):
    username = msg.from_user.first_name or "کاربر"
    await state.update_data(constraints=msg.text)
    data = await state.get_data()

    await msg.answer("در حال طراحی سناریوی تبلیغاتی هستم... ✍️")
    plan = generate_campaign_plan(data, username)
    await msg.answer(plan)
    await msg.answer("✅ سناریو آماده شد!\nاگر مایل هستید تیم ما برای جزئیات بیشتر با شما تماس بگیره، لطفاً شماره تماس یا راه ارتباطی‌تون رو بفرستید 📞")
    await state.set_state(CampaignFlow.contact)

@dp.message(CampaignFlow.contact)
async def save_contact(msg: Message, state: FSMContext):
    username = msg.from_user.first_name or "کاربر"
    phone = msg.text.strip()
    await save_or_update_user(msg.chat.id, username, phone=phone)
    await msg.answer(
        f"ممنون {username}! 🙏 اطلاعاتت ثبت شد. همکاران ما به‌زودی باهات تماس می‌گیرن.\n"
        "اگر خواستی گفت‌وگوی جدیدی شروع کنیم، فقط روی 🎯 بزن 😊"
    )
    await state.clear()

# ====== FastAPI + Webhook
app = FastAPI()

@app.on_event("startup")
async def on_startup():
    await init_db()
    if BASE_URL:
        # آدرس نهایی وبهوک: https://your-app/webhook/<secret>
        await bot.set_webhook(f"{BASE_URL}/webhook/{WEBHOOK_SECRET}")

@app.get("/")
async def health():
    return {"status": "ok"}

@app.post(f"/webhook/{{secret}}")
async def telegram_webhook(secret: str, request: Request):
    if secret != WEBHOOK_SECRET:
        return {"ok": False, "detail": "forbidden"}
    data = await request.json()
    update = Update.model_validate(data, context={"bot": bot})
    await dp.feed_update(bot, update)
    return {"ok": True}

# ====== اجرای محلی (اختیاری)
if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("server_webhook:app", host="0.0.0.0", port=port, reload=True)
