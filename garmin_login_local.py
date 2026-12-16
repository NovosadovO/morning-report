#!/usr/bin/env python3
"""
garmin_login_local.py — разовий логін у Garmin Connect НА ТВОЄМУ КОМПʼЮТЕРІ.

Навіщо: сервер (Railway) не може залогінитись паролем (MFA / блок IP / змінений
пароль), а збережена сесія протухла. Тут ти логінишся зі свого домашнього
інтернету, вводиш код MFA (якщо Garmin попросить) і отримуєш токени.

Як:
  pip install garminconnect
  python garmin_login_local.py
  → введи email, пароль (і код MFA, якщо спитає)
  → скрипт надрукує довгий JSON і збереже його у файл garmin_tokens.json
  → встав цей JSON у змінну GARMIN_TOKENS на Railway (service → Variables)
    і зроби Redeploy. Далі бот сам оновлює і зберігає сесію.

Токени = доступ до твого акаунта Garmin. Нікому не показуй, у чат не кидай.
"""
import getpass
import os
import sys


def main() -> int:
    try:
        import garminconnect
    except ImportError:
        print("Спочатку: pip install garminconnect")
        return 1

    email = os.environ.get("GARMIN_EMAIL") or input("Garmin email: ").strip()
    password = os.environ.get("GARMIN_PASSWORD") or getpass.getpass("Garmin пароль: ")

    client = garminconnect.Garmin(
        email, password,
        prompt_mfa=lambda: input("Код MFA (з пошти/SMS/додатку): ").strip(),
    )
    try:
        client.login()
    except Exception as e:
        print(f"\nЛогін не вдався: {type(e).__name__}: {e}")
        return 2

    try:
        name = client.get_full_name()
    except Exception:
        name = "?"
    dumped = client.client.dumps()
    with open("garmin_tokens.json", "w", encoding="utf-8") as f:
        f.write(dumped)
    print(f"\nОК, залогінено як: {name}")
    print("Токени збережено у garmin_tokens.json. Вміст цього файлу —> змінна GARMIN_TOKENS на Railway.\n")
    print(dumped)
    return 0


if __name__ == "__main__":
    sys.exit(main())
