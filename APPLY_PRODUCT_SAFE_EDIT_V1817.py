from pathlib import Path
import ast
import sys
from datetime import datetime

ROOT = Path(__file__).resolve().parent
TARGET = ROOT / "app" / "commands" / "products.py"

def replace_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise RuntimeError(f"{label}: expected exactly 1 match, found {count}")
    return text.replace(old, new, 1)

def main():
    if not TARGET.exists():
        raise RuntimeError(f"Missing file: {TARGET}")

    original = TARGET.read_text(encoding="utf-8")
    changed = original

    old_import = '''from app.services.message_service import (
    begin_screen,
    send_screen_text,
    track_callback_message,
)
'''
    new_import = '''from app.services.message_service import (
    begin_screen,
    safe_edit_screen,
    send_screen_text,
    track_callback_message,
)
'''
    if "safe_edit_screen," not in changed:
        changed = replace_once(changed, old_import, new_import, "message_service import")

    replacements = [
        (
'''        await update.callback_query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
        await track_callback_message(update, context)
        return
''',
'''        await safe_edit_screen(
            update,
            context,
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
        return
''',
"send_hot_products edit"
        ),
        (
'''        await update.callback_query.edit_message_text(
            categories_text(lang, len(categories)),
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
        await track_callback_message(update, context)
        return
''',
'''        await safe_edit_screen(
            update,
            context,
            categories_text(lang, len(categories)),
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )
        return
''',
"send_categories edit"
        ),
        (
'''    await update.callback_query.edit_message_text(
        product_list_text(
            str(category_item["name"]),
            len(products),
            lang,
            products=products,
            page=page,
            page_size=page_size,
        ),
        parse_mode=ParseMode.HTML,
        reply_markup=product_list_keyboard(
            products,
            category=category,
            page=page,
            page_size=page_size,
            lang=lang,
        ),
    )
    await track_callback_message(update, context)
''',
'''    await safe_edit_screen(
        update,
        context,
        product_list_text(
            str(category_item["name"]),
            len(products),
            lang,
            products=products,
            page=page,
            page_size=page_size,
        ),
        parse_mode=ParseMode.HTML,
        reply_markup=product_list_keyboard(
            products,
            category=category,
            page=page,
            page_size=page_size,
            lang=lang,
        ),
    )
''',
"show_category edit"
        ),
        (
'''    await update.callback_query.edit_message_text(
        product_detail_text(product, quantity, lang),
        parse_mode=ParseMode.HTML,
        reply_markup=product_detail_keyboard(product, quantity, lang),
        disable_web_page_preview=True,
    )
    await track_callback_message(update, context)
''',
'''    await safe_edit_screen(
        update,
        context,
        product_detail_text(product, quantity, lang),
        parse_mode=ParseMode.HTML,
        reply_markup=product_detail_keyboard(product, quantity, lang),
        disable_web_page_preview=True,
    )
''',
"show_product_detail edit"
        ),
    ]

    for old, new, label in replacements:
        changed = replace_once(changed, old, new, label)

    ast.parse(changed, filename=str(TARGET))

    direct_calls = changed.count("update.callback_query.edit_message_text(")
    safe_calls = changed.count("safe_edit_screen(")
    if direct_calls != 0:
        raise RuntimeError(f"Direct edit_message_text calls still remain: {direct_calls}")
    if safe_calls != 4:
        raise RuntimeError(f"Expected 4 safe_edit_screen calls, found {safe_calls}")

    backup_dir = ROOT / "data" / "patch_backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = backup_dir / f"products-before-safe-edit-{stamp}.py"
    backup.write_text(original, encoding="utf-8")

    tmp = TARGET.with_suffix(".py.hotfix_tmp")
    tmp.write_text(changed, encoding="utf-8")
    tmp.replace(TARGET)

    print("[OK] app/commands/products.py patched")
    print("[OK] Python syntax valid")
    print("[OK] 4 product/category edit flows now use safe_edit_screen")
    print(f"[BACKUP] {backup}")
    print("Restart run_BOT.bat.")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[ERROR] {exc}")
        print("No project file was changed.")
        sys.exit(1)
