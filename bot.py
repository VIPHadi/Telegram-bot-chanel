import asyncio
import json
import os
import subprocess
import time
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

# ================= الإعدادات الأساسية =================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
OWNER_ID = int(os.getenv("ADMIN_ID", "123456789"))  # آيدي المالك الأساسي في تلغرام
CHANNEL_ID = os.getenv("CHANNEL_ID", "@your_channel_username")

# مدة التشغيل قبل إعادة التشغيل التلقائي (بالثواني).
# 0 يعني يشتغل بدون توقف. على GitHub Actions نضبطها 19500 ثانية (5 ساعات و25 دقيقة).
RUN_SECONDS = int(os.getenv("RUN_SECONDS", "0"))
# تفعيل الحفظ التلقائي إلى GitHub عند كل تغيير (1 = مفعل، 0 = معطل)
GIT_AUTO_PUSH = os.getenv("GIT_AUTO_PUSH", "0") == "1"

DATA_FILE = Path("bot_data.json")

# حالات المحادثة
WAITING_TEMPLATE_TEXT = 1
WAITING_PROOF_CAPTION = 2
WAITING_DEFAULT_PROOF_TEXT = 3
WAITING_PROOF_COUNT = 4
WAITING_OWNER_NAME = 5
WAITING_ADD_ADMIN = 6


def load_data() -> dict:
    """تحميل الكلايش وعداد دلائل الثقة وبيانات المالك والأدمنية."""
    if DATA_FILE.exists():
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = {}

    data.setdefault("templates", {})
    data.setdefault("next_id", 1)
    data.setdefault("proof_count", 0)
    data.setdefault("default_proof_caption", "✅ إثبات ثقة رقم #{num}")
    data.setdefault("owner_name", "المالك")
    data.setdefault("admins", {})  # {"user_id": "الاسم"}
    return data


def git_sync_data(reason: str = "update bot_data.json") -> None:
    """رفع ملف البيانات إلى مستودع GitHub حتى تبقى محفوظة بعد إعادة التشغيل."""
    if not GIT_AUTO_PUSH:
        return
    try:
        subprocess.run(["git", "add", str(DATA_FILE)], check=False, capture_output=True)
        status = subprocess.run(["git", "diff", "--cached", "--quiet"], check=False)
        if status.returncode != 0:
            subprocess.run(["git", "commit", "-m", reason], check=False, capture_output=True)
            subprocess.run(["git", "push"], check=False, capture_output=True)
    except Exception as e:
        print(f"[git_sync] تعذر الحفظ في GitHub: {e}")


def save_data(data: dict, reason: str = "update bot_data.json") -> None:
    """حفظ البيانات محلياً وفي GitHub إذا كان مفعلاً."""
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    git_sync_data(reason)


def is_owner(update: Update) -> bool:
    user = update.effective_user
    return user is not None and user.id == OWNER_ID


def is_admin(update: Update, data: dict | None = None) -> bool:
    """يتحقق إذا كان المستخدم هو المالك أو أحد الأدمنية المضافين."""
    user = update.effective_user
    if user is None:
        return False
    if user.id == OWNER_ID:
        return True
    if data is None:
        data = load_data()
    return str(user.id) in data.get("admins", {})


def get_actor_name(update: Update, data: dict) -> str:
    """إرجاع اسم المالك أو الأدمن المحفوظ في البوت."""
    user = update.effective_user
    if user is None:
        return "غير معروف"
    if user.id == OWNER_ID:
        return data.get("owner_name", "المالك")
    return data.get("admins", {}).get(str(user.id), user.first_name or str(user.id))


def format_proof_caption(template: str, num: int, publisher_name: str = "") -> str:
    """إدخال رقم دليل الثقة مكان {num} واسم الناشر مكان {by} إن وجد."""
    text = (template or "").strip()
    if not text:
        return f"#{num}"
    has_num = "{num}" in text
    result = text.replace("{num}", str(num)).replace("{by}", publisher_name)
    if not has_num:
        return f"{result}\n\nرقم الدليل: #{num}"
    return result


def main_menu_keyboard(data: dict, owner_view: bool) -> InlineKeyboardMarkup:
    proof_count = data["proof_count"]
    keyboard = [
        [InlineKeyboardButton("📋 الكلايش المحفوظة (للنشر السريع)", callback_data="list_templates")],
        [
            InlineKeyboardButton("➕ إضافة كليشة", callback_data="add_template"),
            InlineKeyboardButton("🗑 حذف كليشة", callback_data="delete_menu"),
        ],
        [InlineKeyboardButton(f"📸 دلائل الثقة المنشورة: {proof_count}", callback_data="proof_help")],
        [
            InlineKeyboardButton("⚙️ نص الثقة الافتراضي", callback_data="edit_proof_default"),
            InlineKeyboardButton("🔢 ضبط عداد الثقة", callback_data="edit_proof_count"),
        ],
    ]
    if owner_view:
        keyboard.append([
            InlineKeyboardButton(f"👑 اسم المالك: {data.get('owner_name', 'المالك')}", callback_data="edit_owner_name"),
            InlineKeyboardButton(f"👥 الأدمنية ({len(data.get('admins', {}))})", callback_data="admins_menu"),
        ])
    return InlineKeyboardMarkup(keyboard)


def back_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔙 رجوع للقائمة الرئيسية", callback_data="main_menu")]])


def dashboard_text(update: Update, data: dict) -> str:
    role = "👑 المالك" if is_owner(update) else "🛠 أدمن"
    name = get_actor_name(update, data)
    return (
        f"👋 أهلاً **{name}** ({role})\n\n"
        f"📢 القناة المرتبطة: `{CHANNEL_ID}`\n"
        f"👑 المالك: **{data.get('owner_name', 'المالك')}**\n"
        f"👥 عدد الأدمنية: **{len(data.get('admins', {}))}**\n"
        f"📋 عدد الكلايش المحفوظة: **{len(data['templates'])}**\n"
        f"📸 عدد دلائل الثقة المنشورة: **{data['proof_count']}**\n"
        f"➡️ الصورة القادمة ستأخذ الرقم: **#{data['proof_count'] + 1}**\n\n"
        "اختر من الأزرار بالأسفل، أو أرسل صورة سكرين مباشرة لنشرها كدليل ثقة:"
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    data = load_data()
    if not is_admin(update, data):
        await update.message.reply_text("⛔ عذراً، هذا البوت خاص بالمالك والأدمنية فقط.")
        return ConversationHandler.END

    await update.message.reply_text(
        dashboard_text(update, data),
        reply_markup=main_menu_keyboard(data, is_owner(update)),
        parse_mode="Markdown",
    )
    return ConversationHandler.END


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    data = load_data()
    if not is_admin(update, data):
        return
    admins_list = data.get("admins", {})
    admins_text = "\n".join([f"  - {name} (`{uid}`)" for uid, name in admins_list.items()]) or "  - لا يوجد أدمنية مضافون بعد"
    await update.message.reply_text(
        f"📊 **الإحصائيات المحفوظة:**\n"
        f"• المالك: **{data.get('owner_name', 'المالك')}**\n"
        f"• عدد صور دلائل الثقة المنشورة: **{data['proof_count']}**\n"
        f"• الرقم القادم: **#{data['proof_count'] + 1}**\n"
        f"• عدد الكلايش: **{len(data['templates'])}**\n"
        f"• الأدمنية ({len(admins_list)}):\n{admins_text}",
        parse_mode="Markdown",
    )


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    data = load_data()
    if not is_admin(update, data):
        return ConversationHandler.END
    context.user_data.pop("pending_photo_id", None)
    context.user_data.pop("pending_photo_caption", None)
    await update.message.reply_text("تم الإلغاء.", reply_markup=main_menu_keyboard(data, is_owner(update)))
    return ConversationHandler.END


async def notify_owner(context: ContextTypes.DEFAULT_TYPE, update: Update, action_text: str) -> None:
    """إبلاغ المالك إذا قام أحد الأدمنية بالنشر."""
    if is_owner(update):
        return
    try:
        await context.bot.send_message(chat_id=OWNER_ID, text=action_text)
    except Exception:
        pass


async def handle_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()

    data = load_data()
    if not is_admin(update, data):
        await query.edit_message_text("⛔ عذراً، هذا البوت خاص بالمالك والأدمنية فقط.")
        return ConversationHandler.END

    cb = query.data
    owner_view = is_owner(update)
    actor_name = get_actor_name(update, data)

    if cb == "main_menu":
        await query.edit_message_text(
            dashboard_text(update, data),
            reply_markup=main_menu_keyboard(data, owner_view),
            parse_mode="Markdown",
        )
        return ConversationHandler.END

    # عرض الكلايش للنشر السريع
    if cb == "list_templates":
        templates = data["templates"]
        if not templates:
            await query.edit_message_text(
                "📭 لا توجد كلايش محفوظة حالياً.\nاضغط على (➕ إضافة كليشة) لإضافة أول كليشة.",
                reply_markup=main_menu_keyboard(data, owner_view),
            )
            return ConversationHandler.END

        keyboard = []
        row = []
        for tid in sorted(templates.keys(), key=lambda x: int(x)):
            preview = templates[tid].strip().splitlines()[0][:18]
            row.append(InlineKeyboardButton(f"#{tid} | {preview}", callback_data=f"preview_{tid}"))
            if len(row) == 2:
                keyboard.append(row)
                row = []
        if row:
            keyboard.append(row)
        keyboard.append([InlineKeyboardButton("🔙 رجوع", callback_data="main_menu")])

        await query.edit_message_text(
            "📋 اختر رقم الكليشة لمعاينتها أو نشرها بالقناة:",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return ConversationHandler.END

    # معاينة كليشة
    if cb.startswith("preview_"):
        tid = cb.split("_", 1)[1]
        content = data["templates"].get(tid)
        if not content:
            await query.edit_message_text(
                "❌ هذه الكليشة غير موجودة.",
                reply_markup=main_menu_keyboard(data, owner_view),
            )
            return ConversationHandler.END

        keyboard = [
            [InlineKeyboardButton(f"🚀 نشر كليشة #{tid} بالقناة الآن", callback_data=f"publish_{tid}")],
            [InlineKeyboardButton("🗑 حذف هذه الكليشة", callback_data=f"del_{tid}")],
            [InlineKeyboardButton("🔙 رجوع للكلايش", callback_data="list_templates")],
        ]
        await query.edit_message_text(
            f"📝 معاينة كليشة رقم #{tid}:\n\n{content}",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return ConversationHandler.END

    # نشر الكليشة
    if cb.startswith("publish_"):
        tid = cb.split("_", 1)[1]
        content = data["templates"].get(tid)
        if not content:
            await query.edit_message_text(
                "❌ هذه الكليشة غير موجودة.",
                reply_markup=main_menu_keyboard(data, owner_view),
            )
            return ConversationHandler.END

        try:
            await context.bot.send_message(chat_id=CHANNEL_ID, text=content)
            await query.edit_message_text(
                f"✅ تم نشر كليشة رقم #{tid} في القناة بنجاح!\nبواسطة: **{actor_name}**",
                reply_markup=main_menu_keyboard(data, owner_view),
                parse_mode="Markdown",
            )
            await notify_owner(context, update, f"📢 قام الأدمن ({actor_name}) بنشر كليشة رقم #{tid} في القناة.")
        except Exception as e:
            await query.edit_message_text(
                f"⚠️ فشل النشر بالقناة. تأكد أن البوت مشرف (Admin) وله صلاحية النشر.\nالتفاصيل: {e}",
                reply_markup=back_keyboard(),
            )
        return ConversationHandler.END

    # قائمة الحذف
    if cb == "delete_menu":
        templates = data["templates"]
        if not templates:
            await query.edit_message_text(
                "📭 لا توجد كلايش لحذفها.",
                reply_markup=main_menu_keyboard(data, owner_view),
            )
            return ConversationHandler.END

        keyboard = [
            [InlineKeyboardButton(f"🗑 حذف #{tid}", callback_data=f"del_{tid}")]
            for tid in sorted(templates.keys(), key=lambda x: int(x))
        ]
        keyboard.append([InlineKeyboardButton("🔙 رجوع", callback_data="main_menu")])
        await query.edit_message_text("اختر الكليشة التي تريد حذفها:", reply_markup=InlineKeyboardMarkup(keyboard))
        return ConversationHandler.END

    # تنفيذ الحذف
    if cb.startswith("del_"):
        tid = cb.split("_", 1)[1]
        if tid in data["templates"]:
            del data["templates"][tid]
            save_data(data, reason=f"delete template #{tid} by {actor_name}")
            await query.edit_message_text(
                f"🗑 تم حذف كليشة رقم #{tid}.",
                reply_markup=main_menu_keyboard(data, owner_view),
            )
        else:
            await query.edit_message_text(
                "❌ الكليشة غير موجودة.",
                reply_markup=main_menu_keyboard(data, owner_view),
            )
        return ConversationHandler.END

    # إضافة كليشة
    if cb == "add_template":
        await query.edit_message_text(
            "✍️ أرسل الآن نص الكليشة الجديدة (أو أرسل /cancel للإلغاء):",
            reply_markup=back_keyboard(),
        )
        return WAITING_TEMPLATE_TEXT

    # معلومات دلائل الثقة
    if cb == "proof_help":
        next_num = data["proof_count"] + 1
        preview_cap = format_proof_caption(data["default_proof_caption"], next_num, actor_name)
        await query.edit_message_text(
            "📸 **نظام دلائل الثقة المرقّمة**\n\n"
            f"• عدد الصور المنشورة حتى الآن: **{data['proof_count']}**\n"
            f"• رقم الصورة القادمة: **#{next_num}**\n\n"
            "فقط أرسل صورة السكرين هنا مباشرة، والبوت يجهّزها بالنص التالي:\n"
            f"`{preview_cap}`\n\n"
            "💡 الرموز المتاحة في نص الثقة الافتراضي:\n"
            "• `{num}` = رقم دليل الثقة التلقائي\n"
            "• `{by}` = اسم المالك أو الأدمن الذي نشر الصورة",
            reply_markup=back_keyboard(),
            parse_mode="Markdown",
        )
        return ConversationHandler.END

    # تعديل نص الثقة الافتراضي
    if cb == "edit_proof_default":
        await query.edit_message_text(
            "⚙️ أرسل النص الافتراضي الجديد لإثباتات الثقة.\n\n"
            "• `{num}` = رقم الدليل التلقائي\n"
            "• `{by}` = اسم المالك أو الأدمن (اختياري)\n\n"
            "أمثلة:\n"
            "`✅ إثبات ثقة رقم #{num}`\n"
            "`✅ ثقة #{num} | بواسطة: {by}`\n"
            "`{num}`\n\n"
            "أو أرسل /cancel للإلغاء:",
            reply_markup=back_keyboard(),
            parse_mode="Markdown",
        )
        return WAITING_DEFAULT_PROOF_TEXT

    # تعديل عداد الثقة يدوياً
    if cb == "edit_proof_count":
        await query.edit_message_text(
            f"🔢 العداد الحالي هو: **{data['proof_count']}** (الصورة القادمة #{data['proof_count'] + 1}).\n\n"
            "أرسل الرقم الجديد الذي تريد أن يحفظه البوت (مثلاً `0` أو `15`)، أو /cancel للإلغاء:",
            reply_markup=back_keyboard(),
            parse_mode="Markdown",
        )
        return WAITING_PROOF_COUNT

    # ==================== إدارة المالك والأدمنية (للمالك فقط) ====================
    if cb == "edit_owner_name":
        if not owner_view:
            await query.edit_message_text("⛔ هذا الخيار للمالك فقط.", reply_markup=back_keyboard())
            return ConversationHandler.END
        await query.edit_message_text(
            f"👑 اسم المالك الحالي: **{data.get('owner_name', 'المالك')}**\n\n"
            "أرسل الآن اسم المالك الجديد (أو /cancel للإلغاء):",
            reply_markup=back_keyboard(),
            parse_mode="Markdown",
        )
        return WAITING_OWNER_NAME

    if cb == "admins_menu":
        if not owner_view:
            await query.edit_message_text("⛔ هذا الخيار للمالك فقط.", reply_markup=back_keyboard())
            return ConversationHandler.END
        admins = data.get("admins", {})
        keyboard = [[InlineKeyboardButton("➕ إضافة أدمن جديد", callback_data="add_admin")]]
        for uid, name in admins.items():
            keyboard.append([InlineKeyboardButton(f"🗑 حذف: {name} ({uid})", callback_data=f"remove_admin_{uid}")])
        keyboard.append([InlineKeyboardButton("🔙 رجوع للقائمة الرئيسية", callback_data="main_menu")])

        lines = "\n".join([f"• **{name}** — `{uid}`" for uid, name in admins.items()]) or "لا يوجد أدمنية مضافون بعد."
        await query.edit_message_text(
            f"👥 **إدارة الأدمنية**\n"
            f"المالك: **{data.get('owner_name', 'المالك')}** (`{OWNER_ID}`)\n\n"
            f"الأدمنية الحاليون ({len(admins)}):\n{lines}",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode="Markdown",
        )
        return ConversationHandler.END

    if cb == "add_admin":
        if not owner_view:
            await query.edit_message_text("⛔ هذا الخيار للمالك فقط.", reply_markup=back_keyboard())
            return ConversationHandler.END
        await query.edit_message_text(
            "➕ لإضافة أدمن جديد، أرسل **الآيدي الرقمي** ثم **الاسم** بسطر واحد أو مفصولاً بمسافة:\n\n"
            "مثال:\n"
            "`987654321 أحمد`\n\n"
            "أو أرسل /cancel للإلغاء:",
            reply_markup=back_keyboard(),
            parse_mode="Markdown",
        )
        return WAITING_ADD_ADMIN

    if cb.startswith("remove_admin_"):
        if not owner_view:
            await query.edit_message_text("⛔ هذا الخيار للمالك فقط.", reply_markup=back_keyboard())
            return ConversationHandler.END
        uid = cb.split("remove_admin_", 1)[1]
        removed_name = data.get("admins", {}).pop(uid, None)
        if removed_name is not None:
            save_data(data, reason=f"remove admin {uid}")
            await query.edit_message_text(
                f"🗑 تم حذف الأدمن **{removed_name}** (`{uid}`) بنجاح.",
                reply_markup=main_menu_keyboard(data, owner_view),
                parse_mode="Markdown",
            )
        else:
            await query.edit_message_text(
                "❌ هذا الأدمن غير موجود.",
                reply_markup=main_menu_keyboard(data, owner_view),
            )
        return ConversationHandler.END

    # ==================== نشر صور دلائل الثقة ====================
    if cb == "publish_proof_default":
        photo_id = context.user_data.pop("pending_photo_id", None)
        if not photo_id:
            await query.edit_message_text(
                "❌ لا توجد صورة جاهزة للنشر.",
                reply_markup=main_menu_keyboard(data, owner_view),
            )
            return ConversationHandler.END

        user_caption = context.user_data.pop("pending_photo_caption", None)
        next_num = data["proof_count"] + 1
        template = user_caption if user_caption is not None else data["default_proof_caption"]
        final_caption = format_proof_caption(template, next_num, actor_name)

        try:
            await context.bot.send_photo(chat_id=CHANNEL_ID, photo=photo_id, caption=final_caption)
            data["proof_count"] = next_num
            save_data(data, reason=f"proof published #{next_num} by {actor_name}")
            await query.edit_message_text(
                f"✅ تم نشر دليل الثقة رقم **#{next_num}** بنجاح!\n"
                f"👤 بواسطة: **{actor_name}**\n"
                f"📊 إجمالي دلائل الثقة المحفوظة الآن: **{next_num}**",
                reply_markup=main_menu_keyboard(data, owner_view),
                parse_mode="Markdown",
            )
            await notify_owner(context, update, f"📸 قام الأدمن ({actor_name}) بنشر دليل الثقة رقم #{next_num}.")
        except Exception as e:
            await query.edit_message_text(
                f"⚠️ فشل نشر الصورة بالقناة.\nالتفاصيل: {e}",
                reply_markup=back_keyboard(),
            )
        return ConversationHandler.END

    if cb == "publish_proof_custom":
        if "pending_photo_id" not in context.user_data:
            await query.edit_message_text(
                "❌ لا توجد صورة جاهزة.",
                reply_markup=main_menu_keyboard(data, owner_view),
            )
            return ConversationHandler.END
        await query.edit_message_text(
            "✍️ أرسل الوصف الذي تريد وضعه تحت الصورة (يمكنك استخدام `{num}` و `{by}`)، أو /cancel للإلغاء:",
            parse_mode="Markdown",
        )
        return WAITING_PROOF_CAPTION

    if cb == "cancel_proof":
        context.user_data.pop("pending_photo_id", None)
        context.user_data.pop("pending_photo_caption", None)
        await query.edit_message_text(
            "تم إلغاء نشر الصورة.",
            reply_markup=main_menu_keyboard(data, owner_view),
        )
        return ConversationHandler.END

    return ConversationHandler.END


async def save_new_template(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    data = load_data()
    if not is_admin(update, data):
        return ConversationHandler.END

    tid = str(data["next_id"])
    data["templates"][tid] = update.message.text
    data["next_id"] += 1
    save_data(data, reason=f"add template #{tid}")

    await update.message.reply_text(
        f"✅ تم حفظ الكليشة بنجاح برقم **#{tid}**!",
        reply_markup=main_menu_keyboard(data, is_owner(update)),
        parse_mode="Markdown",
    )
    return ConversationHandler.END


async def save_default_proof_caption(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    data = load_data()
    if not is_admin(update, data):
        return ConversationHandler.END

    data["default_proof_caption"] = update.message.text
    save_data(data, reason="update default proof caption")

    sample = format_proof_caption(data["default_proof_caption"], data["proof_count"] + 1, get_actor_name(update, data))
    await update.message.reply_text(
        f"✅ تم تحديث نص الثقة الافتراضي!\n\nمعاينة للصورة القادمة:\n{sample}",
        reply_markup=main_menu_keyboard(data, is_owner(update)),
    )
    return ConversationHandler.END


async def save_proof_count(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    data = load_data()
    if not is_admin(update, data):
        return ConversationHandler.END

    raw = update.message.text.strip()
    if not raw.isdigit():
        await update.message.reply_text("❌ الرجاء إرسال رقم صحيح فقط (مثلاً 0 أو 10).")
        return WAITING_PROOF_COUNT

    data["proof_count"] = int(raw)
    save_data(data, reason=f"set proof count to {raw}")

    await update.message.reply_text(
        f"✅ تم تحديث العداد إلى **{data['proof_count']}**.\nالصورة القادمة ستأخذ الرقم **#{data['proof_count'] + 1}**.",
        reply_markup=main_menu_keyboard(data, is_owner(update)),
        parse_mode="Markdown",
    )
    return ConversationHandler.END


async def save_owner_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not is_owner(update):
        return ConversationHandler.END
    data = load_data()
    data["owner_name"] = update.message.text.strip()
    save_data(data, reason="update owner name")
    await update.message.reply_text(
        f"✅ تم حفظ اسم المالك: **{data['owner_name']}**",
        reply_markup=main_menu_keyboard(data, True),
        parse_mode="Markdown",
    )
    return ConversationHandler.END


async def save_new_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not is_owner(update):
        return ConversationHandler.END

    parts = update.message.text.strip().split(maxsplit=1)
    if len(parts) != 2 or not parts[0].isdigit():
        await update.message.reply_text(
            "❌ الصيغة غير صحيحة. أرسل الآيدي الرقمي وبعده الاسم.\nمثال: `987654321 أحمد`",
            parse_mode="Markdown",
        )
        return WAITING_ADD_ADMIN

    uid, name = parts[0], parts[1].strip()
    data = load_data()
    data.setdefault("admins", {})[uid] = name
    save_data(data, reason=f"add admin {uid} ({name})")

    await update.message.reply_text(
        f"✅ تمت إضافة الأدمن **{name}** (`{uid}`) بنجاح!\nيقدر الآن يرسل `/start` وينشر الكلايش ودلائل الثقة.",
        reply_markup=main_menu_keyboard(data, True),
        parse_mode="Markdown",
    )
    return ConversationHandler.END


async def handle_proof_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    data = load_data()
    if not is_admin(update, data):
        return

    photo_id = update.message.photo[-1].file_id
    user_caption = update.message.caption
    context.user_data["pending_photo_id"] = photo_id
    context.user_data["pending_photo_caption"] = user_caption

    next_num = data["proof_count"] + 1
    actor_name = get_actor_name(update, data)
    template = user_caption if user_caption is not None else data["default_proof_caption"]
    preview_caption = format_proof_caption(template, next_num, actor_name)

    keyboard = [
        [InlineKeyboardButton(f"🚀 نشرها برقم #{next_num} الآن", callback_data="publish_proof_default")],
        [InlineKeyboardButton("✍️ تعديل الوصف قبل النشر", callback_data="publish_proof_custom")],
        [InlineKeyboardButton("❌ إلغاء", callback_data="cancel_proof")],
    ]
    await update.message.reply_text(
        f"📸 تم استلام صورة دليل الثقة!\n"
        f"👤 الناشر: **{actor_name}**\n"
        f"📊 العدد الحالي: **{data['proof_count']}** ← ستكون هذه الصورة رقم **#{next_num}**\n\n"
        f"الوصف الذي سيُنشر معها:\n{preview_caption}",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="Markdown",
    )


async def publish_proof_with_custom_caption(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    data = load_data()
    if not is_admin(update, data):
        return ConversationHandler.END

    photo_id = context.user_data.pop("pending_photo_id", None)
    context.user_data.pop("pending_photo_caption", None)
    if not photo_id:
        await update.message.reply_text(
            "❌ لا توجد صورة جاهزة للنشر.",
            reply_markup=main_menu_keyboard(data, is_owner(update)),
        )
        return ConversationHandler.END

    actor_name = get_actor_name(update, data)
    next_num = data["proof_count"] + 1
    final_caption = format_proof_caption(update.message.text, next_num, actor_name)
    try:
        await context.bot.send_photo(chat_id=CHANNEL_ID, photo=photo_id, caption=final_caption)
        data["proof_count"] = next_num
        save_data(data, reason=f"proof published #{next_num} by {actor_name}")
        await update.message.reply_text(
            f"✅ تم نشر دليل الثقة رقم **#{next_num}** مع الوصف المخصص!\n"
            f"👤 بواسطة: **{actor_name}**\n"
            f"📊 إجمالي دلائل الثقة المحفوظة الآن: **{next_num}**",
            reply_markup=main_menu_keyboard(data, is_owner(update)),
            parse_mode="Markdown",
        )
        await notify_owner(context, update, f"📸 قام الأدمن ({actor_name}) بنشر دليل الثقة رقم #{next_num}.")
    except Exception as e:
        await update.message.reply_text(
            f"⚠️ فشل النشر بالقناة.\nالتفاصيل: {e}",
            reply_markup=main_menu_keyboard(data, is_owner(update)),
        )
    return ConversationHandler.END


async def run_bot() -> None:
    if BOT_TOKEN == "YOUR_BOT_TOKEN_HERE":
        raise SystemExit("❌ يرجى وضع توكن البوت الحقيقي في متغير BOT_TOKEN.")

    app = ApplicationBuilder().token(BOT_TOKEN).build()

    conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(handle_callbacks),
            CommandHandler("start", start),
        ],
        states={
            WAITING_TEMPLATE_TEXT: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_new_template)],
            WAITING_PROOF_CAPTION: [MessageHandler(filters.TEXT & ~filters.COMMAND, publish_proof_with_custom_caption)],
            WAITING_DEFAULT_PROOF_TEXT: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_default_proof_caption)],
            WAITING_PROOF_COUNT: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_proof_count)],
            WAITING_OWNER_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_owner_name)],
            WAITING_ADD_ADMIN: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_new_admin)],
        },
        fallbacks=[
            CommandHandler("cancel", cancel),
            CommandHandler("start", start),
            CallbackQueryHandler(handle_callbacks),
        ],
        per_message=False,
    )

    app.add_handler(conv)
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(MessageHandler(filters.PHOTO, handle_proof_photo))

    await app.initialize()
    await app.start()
    await app.updater.start_polling(drop_pending_updates=False)

    print("🤖 البوت يعمل الآن...")
    start_time = time.monotonic()

    try:
        while True:
            await asyncio.sleep(5)
            if RUN_SECONDS > 0 and (time.monotonic() - start_time) >= RUN_SECONDS:
                print("⏳ انتهت مدة الدورة الحالية، جارٍ الإغلاق لإعادة التشغيل التلقائي...")
                break
    finally:
        await app.updater.stop()
        await app.stop()
        await app.shutdown()
        git_sync_data("backup bot_data.json before restart")


def main() -> None:
    asyncio.run(run_bot())


if __name__ == "__main__":
    main()
