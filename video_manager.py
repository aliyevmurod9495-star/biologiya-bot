"""
video_manager.py - Masalalar va Milliy Sertifikat uchun video yechimlar moduli.
Videolar server xotirasini egallamaydi: Telegram bulutidagi file_id va ixtiyoriy
YouTube havolalar SQLite + JSON zaxirada saqlanadi.
"""

import html
import time
import logging
from typing import Dict, Any, Optional, List

from aiogram import Bot
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

import config
import database
import titul_checker

# Admin video qo'shish jarayoni holati: admin_id -> dict
admin_video_states: Dict[int, Dict[str, Any]] = {}

# O'quvchi pullik video uchun chek yuborish holati: user_id -> video_id
student_payment_states: Dict[int, int] = {}

CATEGORY_NAMES = {
    "milliy": "🎯 Milliy Sertifikat",
    "yozma": "✍️ 29 kunlik Yozma",
    "problem": "📐 Masalalar katalogi",
}


def format_duration(seconds: int) -> str:
    if not seconds or seconds <= 0:
        return ""
    mins, secs = divmod(int(seconds), 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


async def is_user_admin(user_id: int) -> bool:
    return user_id in config.ADMIN_IDS or await database.is_admin(user_id)


# ==========================================================
# 1. O'QUVCHI TOMONI: VIDEO KO'RISH VA KATALOG
# ==========================================================

async def send_video_solution_to_user(
    target_message: Message,
    user_id: int,
    video_row: Dict[str, Any],
) -> None:
    """Video yechimni tarifga qarab o'quvchiga yuborish (Telegram file_id + YouTube)"""
    is_free = bool(int(video_row.get("is_free", 1)))
    vid_id = int(video_row["id"])
    title = html.escape(video_row.get("title") or "Video yechim")
    desc = html.escape(video_row.get("description") or "")
    duration_str = format_duration(int(video_row.get("duration") or 0))
    tg_file_id = (video_row.get("telegram_file_id") or "").strip()
    yt_url = (video_row.get("youtube_url") or "").strip()

    # Pullik video bo'lsa obunani tekshirish
    if not is_free:
        sub_info = await database.get_video_subscription_info(user_id)
        if not sub_info.get("has_access"):
            pay_text = (
                f"💎 <b>PULLIK (VIP) VIDEO YECHIM</b>\n\n"
                f"🎬 <b>Masala:</b> {title}\n"
                + (f"⏱ <b>Davomiyligi:</b> {duration_str}\n" if duration_str else "")
                + "\n🔒 Ushbu batafsil video yechim faqat <b>VIP / Obunachi</b> o‘quvchilar uchun ochiq.\n\n"
                "✨ <b>Obuna bo‘lish orqali siz qo‘lga kiritasiz:</b>\n"
                "• Milliy Sertifikat 41–43-yozma ishlarining to‘liq video tahlillari;\n"
                "• 29 kunlik murakkab genetika marafoni video yechimlari;\n"
                "• Barcha pullik amaliy masalalar videolari (1 oy yoki doimiy).\n\n"
                "💳 <i>Obuna narxi va rekvizitlar uchun ustozga yozing yoki to‘lov chekini shu yerga yuboring:</i>"
            )
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="📸 To'lov chekini yuborish", callback_data=f"vpay_start_{vid_id}")],
                [InlineKeyboardButton(text="👨‍🏫 Ustozga yozish (@Murod_Aliyev_9495)", url="https://t.me/Murod_Aliyev_9495")],
                [InlineKeyboardButton(text="🎬 Barcha video yechimlar", callback_data="vcat_menu")],
            ])
            await target_message.answer(pay_text, reply_markup=kb)
            return

    # Ko'rishlar sonini oshirish
    try:
        await database.increment_video_views(vid_id)
    except Exception:
        pass

    badge = "🆓 Bepul" if is_free else "💎 VIP Obuna (Himoyalangan)"
    caption_lines = [f"🎬 <b>{title}</b>"]
    if duration_str:
        caption_lines.append(f"⏱ Davomiyligi: <b>{duration_str}</b>")
    caption_lines.append(f"📌 Tarif: <i>{badge}</i>")
    if desc:
        caption_lines.append(f"\n📝 {desc}")

    caption = "\n".join(caption_lines)

    buttons = []
    if yt_url and yt_url.startswith("http"):
        buttons.append([InlineKeyboardButton(text="▶️ YouTube'da ochish", url=yt_url)])
    buttons.append([InlineKeyboardButton(text="🎬 Barcha video yechimlar", callback_data="vcat_menu")])
    kb = InlineKeyboardMarkup(inline_keyboard=buttons)

    if tg_file_id:
        try:
            await target_message.answer_video(
                video=tg_file_id,
                caption=caption,
                protect_content=(not is_free),
                reply_markup=kb,
            )
            return
        except Exception as e:
            logging.warning(f"Video yuborishda xatolik (id={vid_id}): {e}")
            if not yt_url:
                await target_message.answer(
                    "⚠️ Videoni Telegramdan yuklashda xatolik yuz berdi. Administrator bilan bog'laning.",
                    reply_markup=kb,
                )
                return

    if yt_url:
        await target_message.answer(
            f"{caption}\n\n🔗 <b>Video havolasi:</b> {html.escape(yt_url)}",
            reply_markup=kb,
        )
    else:
        await target_message.answer("⚠️ Ushbu video fayli hali biriktirilmagan.", reply_markup=kb)


async def show_video_solutions_catalog(target_message: Message, user_id: int, edit: bool = False) -> None:
    """Masalalar video yechimlari bosh menyusi"""
    stats = await database.get_video_stats()
    sub_info = await database.get_video_subscription_info(user_id)
    if sub_info.get("has_access"):
        vip_line = f"💎 <b>Video obuna holatingiz:</b> Faol ({sub_info['formatted_date']})"
    else:
        vip_line = "🔓 <b>Video obuna:</b> Faqat 🆓 Bepul videolar ochiq (💎 VIP uchun obuna kerak)"

    milliy_cnt = len(await database.get_videos_by_category("milliy"))
    yozma_cnt = len(await database.get_videos_by_category("yozma"))
    prob_cnt = len(await database.get_videos_by_category("problem"))

    text = (
        "🎬 <b>MASALALAR VA YOZMA ISHLAR VIDEO YECHIMLARI</b>\n\n"
        f"{vip_line}\n"
        f"📚 Jami video yechimlar: <b>{stats['total']} ta</b> "
        f"(🆓 {stats['free']} bepul, 💎 {stats['paid']} pullik)\n\n"
        "Kerakli bo‘limni tanlang:"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"🎯 Milliy Sertifikat ({milliy_cnt} ta)", callback_data="vcat_milliy_1")],
        [InlineKeyboardButton(text=f"✍️ 29 kunlik Yozma ({yozma_cnt} ta)", callback_data="vcat_yozma_1")],
        [InlineKeyboardButton(text=f"📐 Masalalar katalogi ({prob_cnt} ta)", callback_data="vcat_problem_1")],
        [InlineKeyboardButton(text="💳 VIP Video Obuna olish", callback_data="vpay_start_0")],
    ])
    if edit:
        try:
            await target_message.edit_text(text, reply_markup=kb)
            return
        except Exception:
            pass
    await target_message.answer(text, reply_markup=kb)


async def show_category_videos(callback: CallbackQuery, category: str, page: int = 1) -> None:
    """Tanlangan bo'limdagi video yechimlar ro'yxatini sahifalab chiqarish"""
    videos = await database.get_videos_by_category(category)
    cat_title = CATEGORY_NAMES.get(category, "🎬 Video yechimlar")

    if not videos:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 Video katalogiga qaytish", callback_data="vcat_menu")]
        ])
        await callback.message.edit_text(
            f"{cat_title}\n\n⏳ <i>Bu bo‘limga video yechimlar tez kunda yuklanadi.</i>",
            reply_markup=kb,
        )
        return

    per_page = 8
    total_pages = max(1, (len(videos) + per_page - 1) // per_page)
    page = max(1, min(page, total_pages))
    slice_videos = videos[(page - 1) * per_page: page * per_page]

    buttons = []
    for v in slice_videos:
        icon = "🆓" if int(v.get("is_free", 1)) == 1 else "💎"
        dur = format_duration(int(v.get("duration") or 0))
        dur_suffix = f" ({dur})" if dur else ""
        btn_text = f"{icon} {v['title'][:38]}{dur_suffix}"
        buttons.append([InlineKeyboardButton(text=btn_text, callback_data=f"vwatch_{v['id']}")])

    if total_pages > 1:
        nav = []
        if page > 1:
            nav.append(InlineKeyboardButton(text="⬅️ Oldingi", callback_data=f"vcat_{category}_{page-1}"))
        nav.append(InlineKeyboardButton(text=f"📄 {page}/{total_pages}", callback_data="vcat_noop"))
        if page < total_pages:
            nav.append(InlineKeyboardButton(text="Keyingi ➡️", callback_data=f"vcat_{category}_{page+1}"))
        buttons.append(nav)

    buttons.append([InlineKeyboardButton(text="🔙 Video katalogiga qaytish", callback_data="vcat_menu")])

    text = (
        f"<b>{cat_title}</b>\n\n"
        f"🆓 — Hammaga ochiq (Bepul)\n"
        f"💎 — VIP obunachilar uchun\n\n"
        "Ko‘rmoqchi bo‘lgan video yechimni tanlang:"
    )
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


async def show_milliy_variant_videos(callback: CallbackQuery, test_code: str) -> None:
    """Muayyan Milliy Sertifikat variantiga biriktirilgan video yechimlar"""
    videos = await database.get_videos_for_prefix("milliy", f"{test_code}_")
    if not videos:
        await callback.answer("Bu variant uchun video yechimlar hali yuklanmagan.", show_alert=True)
        return
    if len(videos) == 1:
        await send_video_solution_to_user(callback.message, callback.from_user.id, videos[0])
        return

    buttons = []
    for v in videos:
        icon = "🆓" if int(v.get("is_free", 1)) == 1 else "💎"
        buttons.append([InlineKeyboardButton(text=f"{icon} {v['title'][:42]}", callback_data=f"vwatch_{v['id']}")])
    buttons.append([InlineKeyboardButton(text="🔙 Variant menyusiga qaytish", callback_data=f"mvar_{test_code}")])

    await callback.message.answer(
        f"🎬 <b>Variant #{test_code} — Video Yechimlar</b>\n\n"
        "Qaysi savolning video tahlilini ko‘rmoqchisiz?",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


# ==========================================================
# 2. TO'LOV CHEKI YUBORISH VA VIP OBUNA TASDIQLASH
# ==========================================================

async def start_payment_flow(callback: CallbackQuery, video_id: int) -> None:
    user_id = callback.from_user.id
    student_payment_states[user_id] = video_id
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👨‍🏫 Ustozga yozish (@Murod_Aliyev_9495)", url="https://t.me/Murod_Aliyev_9495")],
        [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="vpay_cancel")],
    ])
    await callback.message.answer(
        "💳 <b>VIP VIDEO OBUNANI FAOLLASHTIRISH</b>\n\n"
        "1️⃣ To‘lov shartlari va karta raqamini olish uchun ustozga murojaat qiling: @Murod_Aliyev_9495\n"
        "2️⃣ To‘lovni amalga oshirgach, <b>to‘lov cheki rasmini (skrinshotini) shu chatga yuboring</b>.\n\n"
        "⏳ <i>Chek yuborilishi bilan administrator tasdiqlaydi va barcha 💎 pullik videolar darhol ochiladi!</i>",
        reply_markup=kb,
    )


async def handle_payment_receipt_photo(message: Message, bot: Bot) -> None:
    """O'quvchi yuborgan to'lov cheki rasmini adminga bir bosishda tasdiqlash tugmalari bilan yuborish"""
    user = message.from_user
    user_id = user.id
    requested_vid = student_payment_states.pop(user_id, 0)
    photo_file_id = message.photo[-1].file_id

    admin_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💎 1 oylik Video Obuna (30 kun)", callback_data=f"vadm_vip30_{user_id}_{requested_vid}")],
        [
            InlineKeyboardButton(text="♾ Cheksiz VIP Video", callback_data=f"vadm_viplife_{user_id}_{requested_vid}"),
            InlineKeyboardButton(text="❌ Rad etish", callback_data=f"vadm_vipreject_{user_id}"),
        ],
    ])
    caption = (
        "💳 <b>YANGI VIDEO OBUNA TO‘LOV CHEKI!</b>\n\n"
        f"👤 <b>O‘quvchi:</b> {html.escape(user.full_name or 'Talabgor')}\n"
        f"🆔 <b>ID:</b> <code>{user_id}</code>\n"
        f"🔗 <b>Username:</b> @{user.username or 'yo‘q'}\n\n"
        "Tasdiqlash uchun quyidagi tugmalardan birini bosing:"
    )

    sent_any = False
    for adm_id in await database.get_all_admins():
        try:
            await bot.send_photo(adm_id, photo=photo_file_id, caption=caption, reply_markup=admin_kb)
            sent_any = True
        except Exception as e:
            logging.warning(f"Adminga chek yuborishda xatolik ({adm_id}): {e}")

    if sent_any:
        await message.answer(
            "✅ <b>To‘lov chekingiz adminga yuborildi!</b>\n"
            "Administrator tasdiqlashi bilan sizga bildirishnoma keladi va barcha 💎 pullik videolar ochiladi."
        )
    else:
        await message.answer("⚠️ Chekni yuborishda muammo yuz berdi. Iltimos, @Murod_Aliyev_9495 ga yuboring.")


# ==========================================================
# 3. ADMIN BOSHQARUV PANELI VA VIDEO YUKLASH USTASI
# ==========================================================

async def show_admin_videos_panel(target_message: Message, edit: bool = False) -> None:
    stats = await database.get_video_stats()
    text = (
        "🎬 <b>VIDEO YECHIMLARNI BOSHQARISH PANELI</b>\n\n"
        f"📹 <b>Jami videolar:</b> {stats['total']} ta\n"
        f"🆓 <b>Bepul (ochiq):</b> {stats['free']} ta\n"
        f"💎 <b>Pullik (VIP):</b> {stats['paid']} ta\n"
        f"👁 <b>Jami ko‘rishlar:</b> {stats['views']} marta\n\n"
        "💡 <b>Tezkor usul:</b> Istalgan vaqtda shu chatga to‘g‘ridan-to‘g‘ri <b>video yuborsangiz</b> "
        "(yoki kanalingizdan forward qilsangiz), bot uni avtomatik biriktirishni taklif qiladi!\n"
        "<i>(Server xotirasi sarflanmaydi — faqat Telegram file_id saqlanadi.)</i>\n\n"
        "🔧 <b>VIP buyruqlar:</b>\n"
        "• <code>/video_allow &lt;ID&gt; [kun]</code> — O‘quvchiga pullik videolarni ochish\n"
        "• <code>/video_block &lt;ID&gt;</code> — VIP video obunani yopish"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Telegram video yuklash", callback_data="vadm_add_tg")],
        [InlineKeyboardButton(text="🔗 Faqat YouTube havola qo'shish", callback_data="vadm_add_yt")],
        [InlineKeyboardButton(text=f"📋 Yuklangan videolar ({stats['total']} ta)", callback_data="vadm_list_1")],
        [InlineKeyboardButton(text="📦 Video zaxira faylini olish", callback_data="vadm_backup")],
        [InlineKeyboardButton(text="🔙 Admin paneliga qaytish", callback_data="admin_refresh")],
    ])
    if edit:
        try:
            await target_message.edit_text(text, reply_markup=kb)
            return
        except Exception:
            pass
    await target_message.answer(text, reply_markup=kb)


async def show_admin_videos_list(callback: CallbackQuery, page: int = 1) -> None:
    videos = await database.get_all_videos(limit=200)
    if not videos:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 Orqaga", callback_data="vadm_menu")]
        ])
        await callback.message.edit_text("📭 Hali birorta ham video yechim yuklanmagan.", reply_markup=kb)
        return

    per_page = 8
    total_pages = max(1, (len(videos) + per_page - 1) // per_page)
    page = max(1, min(page, total_pages))
    slice_videos = videos[(page - 1) * per_page: page * per_page]

    buttons = []
    for v in slice_videos:
        icon = "🆓" if int(v.get("is_free", 1)) == 1 else "💎"
        views = int(v.get("views_count") or 0)
        buttons.append([
            InlineKeyboardButton(
                text=f"{icon} {v['title'][:34]} ({views}👁)",
                callback_data=f"vadm_item_{v['id']}",
            )
        ])

    if total_pages > 1:
        nav = []
        if page > 1:
            nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"vadm_list_{page-1}"))
        nav.append(InlineKeyboardButton(text=f"{page}/{total_pages}", callback_data="vcat_noop"))
        if page < total_pages:
            nav.append(InlineKeyboardButton(text="➡️", callback_data=f"vadm_list_{page+1}"))
        buttons.append(nav)

    buttons.append([InlineKeyboardButton(text="🔙 Video boshqaruviga qaytish", callback_data="vadm_menu")])
    await callback.message.edit_text(
        f"📋 <b>YUKLANGAN VIDEO YECHIMLAR ({len(videos)} ta)</b>\n\nTahrirlash yoki o‘chirish uchun tanlang:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


async def show_admin_video_item(callback: CallbackQuery, video_id: int) -> None:
    v = await database.get_video_by_id(video_id)
    if not v:
        await callback.answer("Video topilmadi!", show_alert=True)
        await show_admin_videos_list(callback, 1)
        return

    is_free = int(v.get("is_free", 1)) == 1
    tariff_str = "🆓 Bepul (Hammaga ochiq)" if is_free else "💎 Pullik (VIP)"
    toggle_label = "💎 Pullik qilish" if is_free else "🆓 Bepul qilish"
    cat_name = CATEGORY_NAMES.get(v.get("category", ""), v.get("category", ""))
    dur = format_duration(int(v.get("duration") or 0)) or "Noma'lum"
    has_tg = "✅ Bor" if v.get("telegram_file_id") else "❌ Yo'q"
    yt_str = html.escape(v.get("youtube_url") or "Yo'q")

    text = (
        f"🎬 <b>{html.escape(v['title'])}</b>\n\n"
        f"📂 <b>Bo‘lim:</b> {cat_name}\n"
        f"🔑 <b>Kalit:</b> <code>{html.escape(v['target_key'])}</code>\n"
        f"📌 <b>Tarif:</b> {tariff_str}\n"
        f"📹 <b>Telegram video:</b> {has_tg} ({dur})\n"
        f"🔗 <b>YouTube:</b> {yt_str}\n"
        f"👁 <b>Ko‘rishlar:</b> {v.get('views_count', 0)} marta"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="▶️ Videoni ko'rish", callback_data=f"vwatch_{video_id}")],
        [
            InlineKeyboardButton(text=toggle_label, callback_data=f"vadm_toggle_{video_id}"),
            InlineKeyboardButton(text="🗑 O'chirish", callback_data=f"vadm_del_{video_id}"),
        ],
        [InlineKeyboardButton(text="🔙 Ro'yxatga qaytish", callback_data="vadm_list_1")],
    ])
    await callback.message.edit_text(text, reply_markup=kb)


def _wizard_category_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎯 Milliy Sertifikat variantiga", callback_data="vwiz_cat_milliy")],
        [InlineKeyboardButton(text="✍️ 29 kunlik Yozma marafoniga", callback_data="vwiz_cat_yozma")],
        [InlineKeyboardButton(text="📐 Masalalar katalogiga (Umumiy)", callback_data="vwiz_cat_problem")],
        [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="vwiz_cancel")],
    ])


async def handle_admin_incoming_video(message: Message) -> None:
    """Admin to'g'ridan-to'g'ri video yuborganda biriktirish ustasini boshlash"""
    user_id = message.from_user.id
    video = message.video
    admin_video_states[user_id] = {
        "step": "choose_cat",
        "telegram_file_id": video.file_id,
        "duration": video.duration or 0,
        "youtube_url": "",
        "youtube_only": False,
        "description": (message.caption or "").strip()[:300],
    }
    dur_str = format_duration(video.duration or 0) or "Noma'lum"
    size_mb = round((video.file_size or 0) / (1024 * 1024), 1)
    await message.answer(
        "🎬 <b>Video qabul qilindi!</b>\n"
        f"⏱ Davomiyligi: <b>{dur_str}</b> | 📦 Hajmi: <b>{size_mb} MB</b> (Telegram bulutida)\n\n"
        "Ushbu video yechimni qaysi bo‘limga biriktiramiz?",
        reply_markup=_wizard_category_keyboard(),
    )


async def start_youtube_only_wizard(callback: CallbackQuery) -> None:
    user_id = callback.from_user.id
    admin_video_states[user_id] = {
        "step": "choose_cat",
        "telegram_file_id": "",
        "duration": 0,
        "youtube_url": "",
        "youtube_only": True,
        "description": "",
    }
    await callback.message.edit_text(
        "🔗 <b>YouTube video yechim qo‘shish</b>\n\n"
        "Ushbu video yechim qaysi bo‘limga tegishli?",
        reply_markup=_wizard_category_keyboard(),
    )


def _yozma_wizard_days_kb(page: int = 1) -> InlineKeyboardMarkup:
    per_page = 6
    total_pages = 5  # 29 kun -> 5 sahifa
    page = max(1, min(page, total_pages))
    start_day = (page - 1) * per_page + 1
    end_day = min(start_day + per_page, 30)

    buttons = []
    row = []
    for d in range(start_day, end_day):
        row.append(InlineKeyboardButton(text=f"🗓 {d}-kun", callback_data=f"vwiz_yday_{d}"))
        if len(row) == 3:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)

    nav = []
    if page > 1:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"vwiz_ypage_{page-1}"))
    nav.append(InlineKeyboardButton(text=f"{page}/{total_pages}", callback_data="vcat_noop"))
    if page < total_pages:
        nav.append(InlineKeyboardButton(text="➡️", callback_data=f"vwiz_ypage_{page+1}"))
    buttons.append(nav)
    buttons.append([InlineKeyboardButton(text="❌ Bekor qilish", callback_data="vwiz_cancel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


async def _ask_tariff_step(target_message: Message, state: Dict[str, Any]) -> None:
    state["step"] = "choose_tariff"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🆓 Bepul (Hammaga ochiq)", callback_data="vwiz_free_1")],
        [InlineKeyboardButton(text="💎 Pullik (Faqat VIP obunachilar)", callback_data="vwiz_free_0")],
        [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="vwiz_cancel")],
    ])
    await target_message.answer(
        f"📌 <b>Nom:</b> {html.escape(state['title'])}\n\n"
        "Endi ushbu video yechim uchun <b>tarif turini</b> tanlang:",
        reply_markup=kb,
    )


async def _finalize_wizard_save(target_message: Message, user_id: int, state: Dict[str, Any]) -> None:
    vid_id = await database.upsert_video_solution(
        category=state["category"],
        target_key=state["target_key"],
        title=state["title"],
        description=state.get("description", ""),
        telegram_file_id=state.get("telegram_file_id", ""),
        youtube_url=state.get("youtube_url", ""),
        duration=int(state.get("duration") or 0),
        is_free=int(state.get("is_free", 1)),
        created_by=user_id,
    )
    admin_video_states.pop(user_id, None)
    tariff_badge = "🆓 Bepul" if int(state.get("is_free", 1)) == 1 else "💎 Pullik (VIP)"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="▶️ Videoni tekshirib ko'rish", callback_data=f"vwatch_{vid_id}")],
        [InlineKeyboardButton(text="📋 Barcha videolar", callback_data="vadm_list_1")],
        [InlineKeyboardButton(text="🎬 Video boshqaruvi", callback_data="vadm_menu")],
    ])
    await target_message.answer(
        "✅ <b>Video yechim muvaffaqiyatli saqlandi!</b>\n\n"
        f"🎬 <b>Nomi:</b> {html.escape(state['title'])}\n"
        f"📂 <b>Bo‘lim:</b> {CATEGORY_NAMES.get(state['category'], state['category'])}\n"
        f"📌 <b>Tarif:</b> {tariff_badge}\n"
        "💾 <i>Server xotirasidan 0 KB joy olindi.</i>",
        reply_markup=kb,
    )


async def handle_wizard_callback(callback: CallbackQuery) -> bool:
    """Video boshqaruvi va yuklash ustasi callback'larini qayta ishlash"""
    data = callback.data
    user_id = callback.from_user.id

    # 1. O'quvchi tomoni callbacklari
    if data == "vcat_noop":
        await callback.answer()
        return True
    if data == "vcat_menu":
        await callback.answer()
        await show_video_solutions_catalog(callback.message, user_id, edit=True)
        return True
    if data.startswith("vcat_"):
        await callback.answer()
        parts = data.split("_")
        cat = parts[1]
        page = int(parts[2]) if len(parts) > 2 else 1
        await show_category_videos(callback, cat, page)
        return True
    if data.startswith("vwatch_"):
        await callback.answer()
        vid_id = int(data.split("_")[1])
        v = await database.get_video_by_id(vid_id)
        if not v:
            await callback.message.answer("⚠️ Ushbu video topilmadi.")
            return True
        await send_video_solution_to_user(callback.message, user_id, v)
        return True
    if data.startswith("vmilliy_"):
        await callback.answer()
        test_code = data.split("_", 1)[1]
        await show_milliy_variant_videos(callback, test_code)
        return True
    if data.startswith("vyozma_"):
        await callback.answer()
        _, day_num, prob_idx = data.split("_")
        v = await database.get_video_by_target("yozma", f"{day_num}_{prob_idx}")
        if not v:
            await callback.message.answer("⏳ Bu masala uchun video yechim hali yuklanmagan.")
            return True
        await send_video_solution_to_user(callback.message, user_id, v)
        return True
    if data.startswith("vpay_start_"):
        await callback.answer()
        vid_id = int(data.split("_")[2])
        await start_payment_flow(callback, vid_id)
        return True
    if data == "vpay_cancel":
        student_payment_states.pop(user_id, None)
        await callback.answer("Bekor qilindi")
        await callback.message.edit_text("❌ Chek yuborish bekor qilindi.")
        return True

    # 2. Admin huquqini tekshirish (vadm_ va vwiz_ uchun)
    if not (data.startswith("vadm_") or data.startswith("vwiz_")):
        return False

    if not await is_user_admin(user_id):
        await callback.answer("⚠️ Faqat adminlar uchun!", show_alert=True)
        return True

    if data == "vadm_menu":
        await callback.answer()
        await show_admin_videos_panel(callback.message, edit=True)
        return True
    if data == "vadm_add_tg":
        await callback.answer()
        await callback.message.answer(
            "📹 <b>Telegram video yuboring:</b>\n\n"
            "Shu chatga yechim videosini oddiy video qilib yuboring (yoki yopiq kanalingizdan forward qiling).\n"
            "Video kelishi bilan biriktirish menyusi avtomatik ochiladi!"
        )
        return True
    if data == "vadm_add_yt":
        await callback.answer()
        await start_youtube_only_wizard(callback)
        return True
    if data.startswith("vadm_list_"):
        await callback.answer()
        page = int(data.split("_")[2])
        await show_admin_videos_list(callback, page)
        return True
    if data.startswith("vadm_item_"):
        await callback.answer()
        vid_id = int(data.split("_")[2])
        await show_admin_video_item(callback, vid_id)
        return True
    if data.startswith("vadm_toggle_"):
        vid_id = int(data.split("_")[2])
        new_val = await database.toggle_video_free(vid_id)
        await callback.answer("🆓 Bepul qilindi!" if new_val == 1 else "💎 Pullik qilindi!")
        await show_admin_video_item(callback, vid_id)
        return True
    if data.startswith("vadm_del_"):
        vid_id = int(data.split("_")[2])
        await database.delete_video_solution(vid_id)
        await callback.answer("🗑 Video o'chirildi!", show_alert=True)
        await show_admin_videos_list(callback, 1)
        return True
    if data == "vadm_backup":
        await callback.answer("Zaxira tayyorlanmoqda...")
        from aiogram.types import FSInputFile
        bfile = await database.export_videos_backup()
        await callback.message.answer_document(
            FSInputFile(bfile, filename="video_solutions_backup.json"),
            caption="📦 <b>Video yechimlar zaxira fayli</b>\nGitHub ga yuklab qo‘ysangiz, server qayta ishga tushganda barcha videolar avtomatik tiklanadi.",
        )
        return True

    # VIP obuna tasdiqlash callbacklari
    if data.startswith("vadm_vip30_") or data.startswith("vadm_viplife_"):
        parts = data.split("_")
        days = 30 if data.startswith("vadm_vip30_") else 0
        target_uid = int(parts[2])
        req_vid = int(parts[3]) if len(parts) > 3 else 0
        end_dt = await database.set_video_subscription(target_uid, days=days)
        period_str = f"30 kun ({end_dt.strftime('%d.%m.%Y')} gacha)" if end_dt else "Cheksiz (VIP)"
        await callback.answer(f"✅ VIP video obuna berildi: {period_str}")
        try:
            await callback.message.edit_caption(
                caption=(callback.message.caption or "") + f"\n\n✅ <b>Tasdiqlandi:</b> {period_str}"
            )
        except Exception:
            pass
        try:
            btns = [[InlineKeyboardButton(text="🎬 Video yechimlarni ochish", callback_data="vcat_menu")]]
            if req_vid > 0:
                btns.insert(0, [InlineKeyboardButton(text="▶️ So'ralgan videoni ko'rish", callback_data=f"vwatch_{req_vid}")])
            await callback.bot.send_message(
                target_uid,
                f"🎉 <b>Tabriklaymiz! VIP Video obunangiz faollashtirildi!</b>\n\n"
                f"📅 <b>Amal qilish muddati:</b> {period_str}\n"
                "Endi barcha 💎 pullik video yechimlarni tomosha qilishingiz mumkin!",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=btns),
            )
        except Exception:
            pass
        return True

    if data.startswith("vadm_vipreject_"):
        target_uid = int(data.split("_")[2])
        await callback.answer("❌ Rad etildi")
        try:
            await callback.message.edit_caption(
                caption=(callback.message.caption or "") + "\n\n❌ <b>Chek rad etildi.</b>"
            )
        except Exception:
            pass
        try:
            await callback.bot.send_message(
                target_uid,
                "❌ <b>To‘lov chekingiz tasdiqlanmadi.</b>\n"
                "Iltimos, ma'lumotlarni tekshirib qayta yuboring yoki @Murod_Aliyev_9495 ga murojaat qiling.",
            )
        except Exception:
            pass
        return True

    # 3. Yuklash ustasi (vwiz_*)
    if data == "vwiz_cancel":
        admin_video_states.pop(user_id, None)
        await callback.answer("Bekor qilindi")
        await callback.message.edit_text("❌ Video qo‘shish jarayoni bekor qilindi.")
        return True

    state = admin_video_states.get(user_id)
    if not state:
        await callback.answer("Sessiya eskirgan. Videoni qaytadan yuboring.", show_alert=True)
        return True

    await callback.answer()

    if data == "vwiz_cat_milliy":
        state["category"] = "milliy"
        variants = titul_checker.get_all_variants()
        btns = [
            [InlineKeyboardButton(text=f"📌 {v['title']}", callback_data=f"vwiz_mvar_{v['test_code']}")]
            for v in variants
        ]
        btns.append([InlineKeyboardButton(text="❌ Bekor qilish", callback_data="vwiz_cancel")])
        await callback.message.edit_text(
            "🎯 Qaysi <b>Milliy Sertifikat variantiga</b> biriktiramiz?",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=btns),
        )
        return True

    if data.startswith("vwiz_mvar_"):
        test_code = data.split("_", 2)[2]
        state["test_code"] = test_code
        state["step"] = "enter_milliy_q"
        btns = [
            [
                InlineKeyboardButton(text="✍️ 41-savol", callback_data="vwiz_mq_41"),
                InlineKeyboardButton(text="✍️ 42-savol", callback_data="vwiz_mq_42"),
                InlineKeyboardButton(text="✍️ 43-savol", callback_data="vwiz_mq_43"),
            ],
            [InlineKeyboardButton(text="📝 1–40 Testlar tahlili", callback_data="vwiz_mq_1_40")],
            [InlineKeyboardButton(text="🎯 To'liq variant tahlili", callback_data="vwiz_mq_all")],
            [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="vwiz_cancel")],
        ]
        await callback.message.edit_text(
            f"📌 Variant: <code>{test_code}</code>\n\n"
            "Qaysi savolning video yechimi? Tugmani tanlang yoki savol raqamini yozing (masalan: <code>36</code>):",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=btns),
        )
        return True

    if data.startswith("vwiz_mq_"):
        q_key = data.split("_", 2)[2]
        test_code = state["test_code"]
        label_map = {
            "41": "41-savol yozma yechimi",
            "42": "42-savol yozma yechimi",
            "43": "43-savol yozma yechimi",
            "1_40": "1–40 savollar tahlili",
            "all": "To‘liq variant tahlili",
        }
        q_label = label_map.get(q_key, f"{q_key}-savol yechimi")
        state["target_key"] = f"{test_code}_{q_key}"
        state["title"] = f"Variant {test_code} • {q_label}"
        await _ask_tariff_step(callback.message, state)
        return True

    if data == "vwiz_cat_yozma":
        state["category"] = "yozma"
        await callback.message.edit_text(
            "✍️ <b>29 kunlik Yozma marafoni</b> — kunni tanlang:",
            reply_markup=_yozma_wizard_days_kb(1),
        )
        return True

    if data.startswith("vwiz_ypage_"):
        page = int(data.split("_")[2])
        await callback.message.edit_reply_markup(reply_markup=_yozma_wizard_days_kb(page))
        return True

    if data.startswith("vwiz_yday_"):
        day_num = data.split("_")[2]
        state["yozma_day"] = day_num
        btns = [
            [
                InlineKeyboardButton(text="1-masala", callback_data="vwiz_yprob_1"),
                InlineKeyboardButton(text="2-masala", callback_data="vwiz_yprob_2"),
                InlineKeyboardButton(text="3-masala", callback_data="vwiz_yprob_3"),
            ],
            [InlineKeyboardButton(text="🔙 Kunlarga qaytish", callback_data="vwiz_ypage_1")],
        ]
        await callback.message.edit_text(
            f"🗓 <b>{day_num}-kun</b> — qaysi masalaning video yechimi?",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=btns),
        )
        return True

    if data.startswith("vwiz_yprob_"):
        p_idx = data.split("_")[2]
        day_num = state["yozma_day"]
        state["target_key"] = f"{day_num}_{p_idx}"
        state["title"] = f"{day_num}-kun • {p_idx}-masala video yechimi"
        await _ask_tariff_step(callback.message, state)
        return True

    if data == "vwiz_cat_problem":
        state["category"] = "problem"
        state["target_key"] = f"prob_{int(time.time())}"
        state["step"] = "enter_title"
        await callback.message.edit_text(
            "📐 <b>Masalalar katalogi</b>\n\n"
            "Video yechim uchun sarlavha yozib yuboring (masalan: <i>DNK vodorod bog'lari masalasi</i>):"
        )
        return True

    if data.startswith("vwiz_free_"):
        state["is_free"] = int(data.split("_")[2])
        if state.get("youtube_only"):
            state["step"] = "enter_youtube"
            await callback.message.edit_text(
                "🔗 Endi ushbu video yechimning <b>YouTube havolasini</b> yuboring (https://youtu.be/...):"
            )
        else:
            state["step"] = "enter_youtube"
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="⏭ O'tkazib yuborish (Faqat Telegram video)", callback_data="vwiz_skip_yt")],
                [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="vwiz_cancel")],
            ])
            await callback.message.edit_text(
                "🔗 Agar bu videoning <b>YouTube havolasi</b> ham bo‘lsa, hozir tashlang.\n"
                "Yo‘q bo‘lsa, <b>«O‘tkazib yuborish»</b> tugmasini bosing:",
                reply_markup=kb,
            )
        return True

    if data == "vwiz_skip_yt":
        state["youtube_url"] = ""
        await _finalize_wizard_save(callback.message, user_id, state)
        return True

    return False


async def handle_wizard_text(message: Message) -> bool:
    """Admin video yuklash ustasida matn (nom, savol raqami, YouTube link) kiritganda ishlaydi"""
    user_id = message.from_user.id
    state = admin_video_states.get(user_id)
    if not state:
        return False

    text = (message.text or "").strip()
    step = state.get("step")

    if step == "enter_milliy_q":
        q_clean = text.replace("-savol", "").strip()
        test_code = state["test_code"]
        state["target_key"] = f"{test_code}_{q_clean}"
        state["title"] = f"Variant {test_code} • {q_clean}-savol yechimi"
        await _ask_tariff_step(message, state)
        return True

    if step == "enter_title":
        state["title"] = text[:120]
        await _ask_tariff_step(message, state)
        return True

    if step == "enter_youtube":
        if not text.startswith("http"):
            await message.answer("⚠️ Iltimos, to‘g‘ri havola yuboring (masalan: https://youtu.be/...)")
            return True
        state["youtube_url"] = text
        await _finalize_wizard_save(message, user_id, state)
        return True

    return False
