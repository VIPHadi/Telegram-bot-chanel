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
DEFAULT_MAIN_CHANNEL = os.getenv("CHANNEL_ID", "@your_channel_username")
DEFAULT_PROOF_CHANNEL = os.getenv("PROOF_CHANNEL_ID", DEFAULT_MAIN_CHANNEL)

# مدة التشغيل قبل إعادة التشغيل التلقائي (بالثواني).
# 0 يعني يشتغل بدون توقف. على GitHub Actions نضبطها 19500 ثانية (5 ساعات و25 دقيقة).
RUN_SECONDS = int(os.getenv("RUN_SECONDS", "0"))
# تفعيل الحفظ التلقائي إلى GitHub عند كل تغيير (1 = مفعل، 0 = معطل)
GIT_AUTO_PUSH = os.getenv("GIT_AUTO_PUSH", "0") == "1"

DATA_FILE = Path("bot_data.json")

# حالات المحادثة
WAITING_TEMPLATE_TEXT = 1
WAITING_TEMPLATE_EDIT = 2
WAITING_ALERT_TEXT = 3
WAITING_ALERT_EDIT = 4
WAITING_PROOF_CAPTION = 5
WAITING_DEFAULT_PROOF_TEXT = 6
WAITING_PROOF_COUNT = 7
WAITING_OWNER_NAME = 8
WAITING_ADD_ADMIN = 9
WAITING_MAIN_CHANNEL = 10
WAITING_PROOF_CHANNEL = 11


def load_data() -> dict:
    """تحميل الكلايش والتنبيهات وعداد الثقة والقنوات وبيانات المالك والأدمنية."""
    if DATA_FILE.exists():
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = {}

    data.setdefault("templates", {})
    data.setdefault("next_id", 1)
    data.setdefault("alerts", {})
    data.setdefault("next_alert_id", 1)
    data.setdefault("proof_count", 0)
    data.setdefault("default_proof_caption", "✅ إثبات ثقة رقم #{num}")
    data.setdefault("owner_name", "المالك")
    data.setdefault("admins", {})  # {"user_id": "الاسم"}
    data.setdefault("main_channel", DEFAULT_MAIN_CHANNEL)
    data.setdefault("proof_channel", DEFAULT_PROOF_CHANNEL)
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
    user = update.effective_user
    if user is None:
        return False
    if user.id == OWNER_ID:
        return True
    if data is None:
        data = load_data()
    return str(user.id) in data.get("admins", {})


def get_actor_name(update: Update, data: dict) -> str:
    user = update.effective_user
    if user is None:
        return "غير معروف"
    if user.id == OWNER_ID:
        return data.get("owner_name", "المالك")
    return data.get("admins", {}).get(str(user.id), user.first_name or str(user.id))


def format_proof_caption(template: str, num: int, publisher_name: str = "") -> str:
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
        [
            InlineKeyboardButton(f"📋 الكلايش ({len(data['templates'])})", callback_data="list_templates"),
            InlineKeyboardButton(f"🚨 التنبيهات ({len(data['alerts'])})", callback_data="list_alerts"),
        ],
        [
            InlineKeyboardButton("➕ إضافة كليشة", callback_data="add_template"),
            InlineKeyboardButton("➕ إضافة تنبيه", callback_data="add_alert"),
        ],
        [InlineKeyboardButton(f"📸 دلائل الثقة المنشورة: {proof_count}", callback_data="proof_help")],
        [
            InlineKeyboardButton("⚙️ نص الثقة الافتراضي", callback_data="edit_proof_default"),
        ],
    ]
    if owner_view:
        keyboard.append([
            InlineKeyboardButton("🔢 ضبط عداد الثقة", callback_data="edit_proof_count"),
            InlineKeyboardButton("🔄 تصفير دلائل الثقة", callback_data="reset_proof_count"),
        ])
        keyboard.append([
            InlineKeyboardButton("📡 إعدادات القنوات", callback_data="channels_menu"),
            InlineKeyboardButton(f"👥 الأدمنية ({len(data.get('admins', {}))})", callback_data="admins_menu"),
        ])
        keyboard.append([
            InlineKeyboardButton(f"👑 اسم المالك: {data.get('owner_name', 'المالك')}", callback_data="edit_owner_name"),
        ])
    return InlineKeyboardMarkup(keyboard)


def back_keyboard(target: str = "main_menu") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔙 رجوع", callback_data=target)]])


def dashboard_text(update: Update, data: dict) -> str:
    role = "👑 المالك" if is_owner(update) else "🛠 أدمن"
    name = get_actor_name(update, data)
    return (
        f"👋 أهلاً **{name}** ({role})\n\n"
        f"📢 القناة الرئيسية (كلايش + تنبيهات): `{data['main_channel']}`\n"
        f"🛡 قناة دلائل الثقة: `{data['proof_channel']}`\n"
        f"📋 الكلايش: **{len(data['templates'])}** | 🚨 التنبيهات: **{len(data['alerts'])}**\n"
        f"📸 دلائل الثقة المنشورة: **{data['proof_count']}** (القادم: **#{data['proof_count'] + 1}**)\n\n"
        "اختر من الأزرار بالأسفل، أو أرسل صورة سكرين مباشرة لنشرها في قناة دلائل الثقة:"
    )


async def notify_owner(context: ContextTypes.DEFAULT_TYPE, update: Update, action_text: str) -> None:
    if is_owner(update):
        return
    try:
        await context.bot.send_message(chat_id=OWNER_ID, text=action_text)
    except Exception:
        pass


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
    admins_text = "\n".join([f"  - {name} (`{uid}`)" for uid, name in admins_list.items()]) or "  - لا يوجد أدمنية مضافون"
    await update.message.reply_text(
        f"📊 **الإحصائيات والإعدادات:**\n"
        f"• القناة الرئيسية: `{data['main_channel']}`\n"
        f"• قناة دلائل الثقة: `{data['proof_channel']}`\n"
        f"• عدد الكلايش: **{len(data['templates'])}**\n"
        f"• عدد التنبيهات: **{len(data['alerts'])}**\n"
        f"• صور دلائل الثقة المنشورة: **{data['proof_count']}** (القادم: **#{data['proof_count'] + 1}**)\n"
        f"• المالك: **{data.get('owner_name', 'المالك')}**\n"
        f"• الأدمنية ({len(admins_list)}):\n{admins_text}",
        parse_mode="Markdown",
    )


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    data = load_data()
    if not is_admin(update, data):
        return ConversationHandler.END
    context.user_data.pop("pending_photo_id", None)
    context.user_data.pop("pending_photo_caption", None)
    context.user_data.pop("edit_template_id", None)
    context.user_data.pop("edit_alert_id", None)
    await update.message.reply_text("تم الإلغاء.", reply_markup=main_menu_keyboard(data, is_owner(update)))
    return ConversationHandler.END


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
    main_ch = data["main_channel"]
    proof_ch = data["proof_channel"]

    if cb == "main_menu":
        await query.edit_message_text(
            dashboard_text(update, data),
            reply_markup=main_menu_keyboard(data, owner_view),
            parse_mode="Markdown",
        )
        return ConversationHandler.END

    # ==================== الكلايش (القناة الرئيسية) ====================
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
            row.append(InlineKeyboardButton(f"#{tid} | {preview}", callback_data=f"preview_tpl_{tid}"))
            if len(row) == 2:
                keyboard.append(row)
                row = []
        if row:
            keyboard.append(row)
        keyboard.append([
            InlineKeyboardButton("➕ إضافة كليشة", callback_data="add_template"),
            InlineKeyboardButton("🔙 رجوع", callback_data="main_menu"),
        ])

        await query.edit_message_text(
            f"📋 **الكلايش المحفوظة** (تُنشر في: `{main_ch}`)\nاختر رقم الكليشة:",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode="Markdown",
        )
        return ConversationHandler.END

    if cb.startswith("preview_tpl_"):
        tid = cb.split("preview_tpl_", 1)[1]
        content = data["templates"].get(tid)
        if not content:
            await query.edit_message_text("❌ هذه الكليشة غير موجودة.", reply_markup=back_keyboard("list_templates"))
            return ConversationHandler.END

        keyboard = [
            [InlineKeyboardButton(f"🚀 نشر كليشة #{tid} بالقناة الرئيسية", callback_data=f"publish_tpl_{tid}")],
            [
                InlineKeyboardButton("✏️ تعديل", callback_data=f"edit_tpl_{tid}"),
                InlineKeyboardButton("🗑 حذف", callback_data=f"del_tpl_{tid}"),
            ],
            [InlineKeyboardButton("🔙 رجوع للكلايش", callback_data="list_templates")],
        ]
        await query.edit_message_text(
            f"📝 معاينة كليشة رقم #{tid}:\n\n{content}",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return ConversationHandler.END

    if cb.startswith("publish_tpl_"):
        tid = cb.split("publish_tpl_", 1)[1]
        content = data["templates"].get(tid)
        if not content:
            await query.edit_message_text("❌ هذه الكليشة غير موجودة.", reply_markup=back_keyboard("list_templates"))
            return ConversationHandler.END

        try:
            await context.bot.send_message(chat_id=main_ch, text=content)
            await query.edit_message_text(
                f"✅ تم نشر كليشة رقم #{tid} في القناة الرئيسية (`{main_ch}`)!\nبواسطة: **{actor_name}**",
                reply_markup=main_menu_keyboard(data, owner_view),
                parse_mode="Markdown",
            )
            await notify_owner(context, update, f"📢 قام الأدمن ({actor_name}) بنشر كليشة #{tid} في القناة الرئيسية.")
        except Exception as e:
            await query.edit_message_text(
                f"⚠️ فشل النشر في القناة الرئيسية (`{main_ch}`).\nالتفاصيل: {e}",
                reply_markup=back_keyboard("list_templates"),
                parse_mode="Markdown",
            )
        return ConversationHandler.END

    if cb == "add_template":
        await query.edit_message_text(
            "✍️ أرسل الآن نص الكليشة الجديدة (أو أرسل /cancel للإلغاء):",
            reply_markup=back_keyboard("list_templates"),
        )
        return WAITING_TEMPLATE_TEXT

    if cb.startswith("edit_tpl_"):
        tid = cb.split("edit_tpl_", 1)[1]
        if tid not in data["templates"]:
            await query.edit_message_text("❌ هذه الكليشة غير موجودة.", reply_markup=back_keyboard("list_templates"))
            return ConversationHandler.END
        context.user_data["edit_template_id"] = tid
        await query.edit_message_text(
            f"✏️ أرسل النص الجديد لاستبدال كليشة **#{tid}** (أو /cancel للإلغاء):",
            reply_markup=back_keyboard("list_templates"),
            parse_mode="Markdown",
        )
        return WAITING_TEMPLATE_EDIT

    if cb.startswith("del_tpl_"):
        tid = cb.split("del_tpl_", 1)[1]
        if tid in data["templates"]:
            del data["templates"][tid]
            save_data(data, reason=f"delete template #{tid} by {actor_name}")
            await query.edit_message_text(
                f"🗑 تم حذف كليشة رقم #{tid}.",
                reply_markup=main_menu_keyboard(data, owner_view),
            )
        else:
            await query.edit_message_text("❌ الكليشة غير موجودة.", reply_markup=back_keyboard("list_templates"))
        return ConversationHandler.END

    # ==================== التنبيهات (القناة الرئيسية) ====================
    if cb == "list_alerts":
        alerts = data["alerts"]
        if not alerts:
            await query.edit_message_text(
                "📭 لا توجد كليشات تنبيه محفوظة حالياً.\nاضغط على (➕ إضافة تنبيه) لإضافة أول تنبيه.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("➕ إضافة تنبيه جديد", callback_data="add_alert")],
                    [InlineKeyboardButton("🔙 رجوع", callback_data="main_menu")],
                ]),
            )
            return ConversationHandler.END

        keyboard = []
        row = []
        for aid in sorted(alerts.keys(), key=lambda x: int(x)):
            preview = alerts[aid].strip().splitlines()[0][:18]
            row.append(InlineKeyboardButton(f"🚨 #{aid} | {preview}", callback_data=f"preview_alt_{aid}"))
            if len(row) == 2:
                keyboard.append(row)
                row = []
        if row:
            keyboard.append(row)
        keyboard.append([
            InlineKeyboardButton("➕ إضافة تنبيه", callback_data="add_alert"),
            InlineKeyboardButton("🔙 رجوع", callback_data="main_menu"),
        ])

        await query.edit_message_text(
            f"🚨 **كليشات التنبيهات** (تُنشر في: `{main_ch}`)\nاختر رقم التنبيه لمعاينته أو تعديله أو نشره:",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode="Markdown",
        )
        return ConversationHandler.END

    if cb.startswith("preview_alt_"):
        aid = cb.split("preview_alt_", 1)[1]
        content = data["alerts"].get(aid)
        if not content:
            await query.edit_message_text("❌ هذا التنبيه غير موجود.", reply_markup=back_keyboard("list_alerts"))
            return ConversationHandler.END

        keyboard = [
            [InlineKeyboardButton(f"🚨 نشر تنبيه #{aid} بالقناة الرئيسية", callback_data=f"publish_alt_{aid}")],
            [
                InlineKeyboardButton("✏️ تعديل", callback_data=f"edit_alt_{aid}"),
                InlineKeyboardButton("🗑 حذف", callback_data=f"del_alt_{aid}"),
            ],
            [InlineKeyboardButton("🔙 رجوع للتنبيهات", callback_data="list_alerts")],
        ]
        await query.edit_message_text(
            f"🚨 معاينة تنبيه رقم #{aid}:\n\n{content}",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return ConversationHandler.END

    if cb.startswith("publish_alt_"):
        aid = cb.split("publish_alt_", 1)[1]
        content = data["alerts"].get(aid)
        if not content:
            await query.edit_message_text("❌ هذا التنبيه غير موجود.", reply_markup=back_keyboard("list_alerts"))
            return ConversationHandler.END

        try:
            await context.bot.send_message(chat_id=main_ch, text=content)
            await query.edit_message_text(
                f"✅ تم نشر التنبيه رقم #{aid} في القناة الرئيسية (`{main_ch}`)!\nبواسطة: **{actor_name}**",
                reply_markup=main_menu_keyboard(data, owner_view),
                parse_mode="Markdown",
            )
            await notify_owner(context, update, f"🚨 قام الأدمن ({actor_name}) بنشر تنبيه #{aid} في القناة الرئيسية.")
        except Exception as e:
            await query.edit_message_text(
                f"⚠️ فشل نشر التنبيه في القناة الرئيسية (`{main_ch}`).\nالتفاصيل: {e}",
                reply_markup=back_keyboard("list_alerts"),
                parse_mode="Markdown",
            )
        return ConversationHandler.END

    if cb == "add_alert":
        await query.edit_message_text(
            "🚨 أرسل الآن نص كليشة التنبيه الجديدة (أو أرسل /cancel للإلغاء):",
            reply_markup=back_keyboard("list_alerts"),
        )
        return WAITING_ALERT_TEXT

    if cb.startswith("edit_alt_"):
        aid = cb.split("edit_alt_", 1)[1]
        if aid not in data["alerts"]:
            await query.edit_message_text("❌ هذا التنبيه غير موجود.", reply_markup=back_keyboard("list_alerts"))
            return ConversationHandler.END
        context.user_data["edit_alert_id"] = aid
        await query.edit_message_text(
            f"✏️ أرسل النص الجديد لتعديل تنبيه **#{aid}** (أو /cancel للإلغاء):",
            reply_markup=back_keyboard("list_alerts"),
            parse_mode="Markdown",
        )
        return WAITING_ALERT_EDIT

    if cb.startswith("del_alt_"):
        aid = cb.split("del_alt_", 1)[1]
        if aid in data["alerts"]:
            del data["alerts"][aid]
            save_data(data, reason=f"delete alert #{aid} by {actor_name}")
            await query.edit_message_text(
                f"🗑 تم حذف تنبيه رقم #{aid}.",
                reply_markup=main_menu_keyboard(data, owner_view),
            )
        else:
            await query.edit_message_text("❌ التنبيه غير موجود.", reply_markup=back_keyboard("list_alerts"))
        return ConversationHandler.END

    # ==================== إعدادات القنوات (للمالك فقط) ====================
    if cb == "channels_menu":
        if not owner_view:
            await query.edit_message_text("⛔ هذا الخيار للمالك فقط.", reply_markup=back_keyboard())
            return ConversationHandler.END

        keyboard = [
            [InlineKeyboardButton("📢 تغيير القناة الرئيسية (كلايش + تنبيهات)", callback_data="set_main_channel")],
            [InlineKeyboardButton("🛡 تغيير قناة دلائل الثقة", callback_data="set_proof_channel")],
            [InlineKeyboardButton("🔙 رجوع للقائمة الرئيسية", callback_data="main_menu")],
        ]
        await query.edit_message_text(
            "📡 **إعدادات القنوات المفصولة**\n\n"
            f"• القناة الرئيسية (الكلايش + التنبيهات):\n`{main_ch}`\n\n"
            f"• قناة دلائل الثقة (الصور المرقّمة):\n`{proof_ch}`\n\n"
            "💡 تأكد أن البوت مشرف (Admin) ويمتلك صلاحية النشر في **كلتا** القناتين.",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode="Markdown",
        )
        return ConversationHandler.END

    if cb == "set_main_channel":
        if not owner_view:
            await query.edit_message_text("⛔ تغيير القنوات مسموح للمالك فقط.", reply_markup=back_keyboard())
            return ConversationHandler.END
        await query.edit_message_text(
            "📢 أرسل الآن يوزر القناة الرئيسية (مثل `@main_channel`) أو الآيدي الرقمي (مثل `-1001234567890`):",
            reply_markup=back_keyboard("channels_menu"),
            parse_mode="Markdown",
        )
        return WAITING_MAIN_CHANNEL

    if cb == "set_proof_channel":
        if not owner_view:
            await query.edit_message_text("⛔ تغيير القنوات مسموح للمالك فقط.", reply_markup=back_keyboard())
            return ConversationHandler.END
        await query.edit_message_text(
            "🛡 أرسل الآن يوزر قناة دلائل الثقة (مثل `@proof_channel`) أو الآيدي الرقمي (مثل `-1009876543210`):",
            reply_markup=back_keyboard("channels_menu"),
            parse_mode="Markdown",
        )
        return WAITING_PROOF_CHANNEL

    # ==================== دلائل الثقة (قناة الثقة المنفصلة) ====================
    if cb == "proof_help":
        next_num = data["proof_count"] + 1
        preview_cap = format_proof_caption(data["default_proof_caption"], next_num, actor_name)
        await query.edit_message_text(
            "📸 **نظام دلائل الثقة المرقّمة**\n\n"
            f"• تُنشر في قناة الثقة: `{proof_ch}`\n"
            f"• عدد الصور المنشورة حتى الآن: **{data['proof_count']}**\n"
            f"• رقم الصورة القادمة: **#{next_num}**\n\n"
            "فقط أرسل صورة السكرين هنا مباشرة، والبوت يجهّزها بالنص التالي:\n"
            f"`{preview_cap}`\n\n"
            "💡 الرموز المتاحة:\n"
            "• `{num}` = رقم دليل الثقة التلقائي\n"
            "• `{by}` = اسم المالك أو الأدمن الناشر",
            reply_markup=back_keyboard(),
            parse_mode="Markdown",
        )
        return ConversationHandler.END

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

    if cb == "edit_proof_count":
        if not owner_view:
            await query.edit_message_text("⛔ هذا الخيار للمالك فقط.", reply_markup=back_keyboard())
            return ConversationHandler.END
        await query.edit_message_text(
            f"🔢 العداد الحالي هو: **{data['proof_count']}** (الصورة القادمة #{data['proof_count'] + 1}).\n\n"
            "أرسل الرقم الجديد الذي تريد أن يحفظه البوت (مثلاً `0` أو `15`)، أو /cancel للإلغاء:",
            reply_markup=back_keyboard(),
            parse_mode="Markdown",
        )
        return WAITING_PROOF_COUNT

    if cb == "reset_proof_count":
        if not owner_view:
            await query.edit_message_text("⛔ تصفير دلائل الثقة مسموح للمالك فقط.", reply_markup=back_keyboard())
            return ConversationHandler.END
        keyboard = [
            [InlineKeyboardButton("✅ نعم، صفّر العداد إلى 0 الآن", callback_data="confirm_reset_proof_count")],
            [InlineKeyboardButton("❌ إلغاء", callback_data="main_menu")],
        ]
        await query.edit_message_text(
            f"⚠️ هل أنت متأكد أنك تريد **تصفير** عداد صور دلائل الثقة؟\n"
            f"العدد الحالي: **{data['proof_count']}** ← سيصبح **0** (والصورة القادمة ستبدأ من **#1**).",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode="Markdown",
        )
        return ConversationHandler.END

    if cb == "confirm_reset_proof_count":
        if not owner_view:
            await query.edit_message_text("⛔ تصفير دلائل الثقة مسموح للمالك فقط.", reply_markup=back_keyboard())
            return ConversationHandler.END
        data["proof_count"] = 0
        save_data(data, reason="reset proof count to 0 by owner")
        await query.edit_message_text(
            "🔄 تم تصفير عداد دلائل الثقة بنجاح إلى **0**!\nالصورة القادمة ستأخذ الرقم **#1**.",
            reply_markup=main_menu_keyboard(data, owner_view),
            parse_mode="Markdown",
        )
        return ConversationHandler.END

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
            await context.bot.send_photo(chat_id=proof_ch, photo=photo_id, caption=final_caption)
            data["proof_count"] = next_num
            save_data(data, reason=f"proof published #{next_num} by {actor_name}")
            await query.edit_message_text(
                f"✅ تم نشر دليل الثقة رقم **#{next_num}** في قناة الثقة (`{proof_ch}`)!\n"
                f"👤 بواسطة: **{actor_name}**\n"
                f"📊 إجمالي دلائل الثقة المحفوظة الآن: **{next_num}**",
                reply_markup=main_menu_keyboard(data, owner_view),
                parse_mode="Markdown",
            )
            await notify_owner(context, update, f"📸 قام الأدمن ({actor_name}) بنشر دليل الثقة رقم #{next_num} في قناة الثقة.")
        except Exception as e:
            await query.edit_message_text(
                f"⚠️ فشل نشر الصورة في قناة الثقة (`{proof_ch}`).\nالتفاصيل: {e}",
                reply_markup=back_keyboard(),
                parse_mode="Markdown",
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
            "➕ لإضافة أدمن جديد، أرسل **الآيدي الرقمي** ثم **الاسم**:\n\n"
            "مثال:\n"
            "`987654321 أحمد`\n\n"
            "أو أرسل /cancel للإلغاء:",
            reply_markup=back_keyboard("admins_menu"),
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
            await query.edit_message_text("❌ هذا الأدمن غير موجود.", reply_markup=back_keyboard("admins_menu"))
        return ConversationHandler.END

    return ConversationHandler.END


# ==================== دوال استقبال النصوص ====================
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


async def save_edited_template(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    data = load_data()
    if not is_admin(update, data):
        return ConversationHandler.END
    tid = context.user_data.pop("edit_template_id", None)
    if not tid or tid not in data["templates"]:
        await update.message.reply_text("❌ تعذر العثور على الكليشة.", reply_markup=main_menu_keyboard(data, is_owner(update)))
        return ConversationHandler.END
    data["templates"][tid] = update.message.text
    save_data(data, reason=f"edit template #{tid}")
    await update.message.reply_text(
        f"✅ تم تعديل كليشة رقم **#{tid}** بنجاح!",
        reply_markup=main_menu_keyboard(data, is_owner(update)),
        parse_mode="Markdown",
    )
    return ConversationHandler.END


async def save_new_alert(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    data = load_data()
    if not is_admin(update, data):
        return ConversationHandler.END
    aid = str(data["next_alert_id"])
    data["alerts"][aid] = update.message.text
    data["next_alert_id"] += 1
    save_data(data, reason=f"add alert #{aid}")
    await update.message.reply_text(
        f"✅ تم حفظ كليشة التنبيه برقم **#{aid}**!",
        reply_markup=main_menu_keyboard(data, is_owner(update)),
        parse_mode="Markdown",
    )
    return ConversationHandler.END


async def save_edited_alert(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    data = load_data()
    if not is_admin(update, data):
        return ConversationHandler.END
    aid = context.user_data.pop("edit_alert_id", None)
    if not aid or aid not in data["alerts"]:
        await update.message.reply_text("❌ تعذر العثور على التنبيه.", reply_markup=main_menu_keyboard(data, is_owner(update)))
        return ConversationHandler.END
    data["alerts"][aid] = update.message.text
    save_data(data, reason=f"edit alert #{aid}")
    await update.message.reply_text(
        f"✅ تم تعديل التنبيه رقم **#{aid}** بنجاح!",
        reply_markup=main_menu_keyboard(data, is_owner(update)),
        parse_mode="Markdown",
    )
    return ConversationHandler.END


async def save_main_channel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not is_owner(update):
        return ConversationHandler.END
    data = load_data()
    data["main_channel"] = update.message.text.strip()
    save_data(data, reason="update main channel")
    await update.message.reply_text(
        f"✅ تم تحديث القناة الرئيسية إلى: `{data['main_channel']}`",
        reply_markup=main_menu_keyboard(data, True),
        parse_mode="Markdown",
    )
    return ConversationHandler.END


async def save_proof_channel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not is_owner(update):
        return ConversationHandler.END
    data = load_data()
    data["proof_channel"] = update.message.text.strip()
    save_data(data, reason="update proof channel")
    await update.message.reply_text(
        f"✅ تم تحديث قناة دلائل الثقة إلى: `{data['proof_channel']}`",
        reply_markup=main_menu_keyboard(data, True),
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
    if not is_owner(update):
        await update.message.reply_text("⛔ تعديل أو تصفير عداد دلائل الثقة مسموح للمالك فقط.")
        return ConversationHandler.END
    data = load_data()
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
        f"✅ تمت إضافة الأدمن **{name}** (`{uid}`) بنجاح!",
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
        [InlineKeyboardButton(f"🚀 نشرها برقم #{next_num} في قناة الثقة", callback_data="publish_proof_default")],
        [InlineKeyboardButton("✍️ تعديل الوصف قبل النشر", callback_data="publish_proof_custom")],
        [InlineKeyboardButton("❌ إلغاء", callback_data="cancel_proof")],
    ]
    await update.message.reply_text(
        f"📸 تم استلام صورة دليل الثقة!\n"
        f"🛡 الوجهة: `{data['proof_channel']}`\n"
        f"👤 الناشر: **{actor_name}**\n"
        f"📊 العدد الحالي: **{data['proof_count']}** ← رقم هذه الصورة: **#{next_num}**\n\n"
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
    proof_ch = data["proof_channel"]
    try:
        await context.bot.send_photo(chat_id=proof_ch, photo=photo_id, caption=final_caption)
        data["proof_count"] = next_num
        save_data(data, reason=f"proof published #{next_num} by {actor_name}")
        await update.message.reply_text(
            f"✅ تم نشر دليل الثقة رقم **#{next_num}** في قناة الثقة (`{proof_ch}`)!\n"
            f"👤 بواسطة: **{actor_name}**\n"
            f"📊 إجمالي دلائل الثقة المحفوظة الآن: **{next_num}**",
            reply_markup=main_menu_keyboard(data, is_owner(update)),
            parse_mode="Markdown",
        )
        await notify_owner(context, update, f"📸 قام الأدمن ({actor_name}) بنشر دليل الثقة رقم #{next_num} في قناة الثقة.")
    except Exception as e:
        await update.message.reply_text(
            f"⚠️ فشل نشر الصورة في قناة الثقة (`{proof_ch}`).\nالتفاصيل: {e}",
            reply_markup=main_menu_keyboard(data, is_owner(update)),
            parse_mode="Markdown",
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
            WAITING_TEMPLATE_EDIT: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_edited_template)],
            WAITING_ALERT_TEXT: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_new_alert)],
            WAITING_ALERT_EDIT: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_edited_alert)],
            WAITING_PROOF_CAPTION: [MessageHandler(filters.TEXT & ~filters.COMMAND, publish_proof_with_custom_caption)],
            WAITING_DEFAULT_PROOF_TEXT: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_default_proof_caption)],
            WAITING_PROOF_COUNT: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_proof_count)],
            WAITING_OWNER_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_owner_name)],
            WAITING_ADD_ADMIN: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_new_admin)],
            WAITING_MAIN_CHANNEL: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_main_channel)],
            WAITING_PROOF_CHANNEL: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_proof_channel)],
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
