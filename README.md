# Как запустить бота (минут 20, лучше с компа)

## 1. Создай Telegram-бота
1. В Telegram найди **@BotFather**, напиши `/newbot`.
2. Придумай имя и юзернейм (должен заканчиваться на `bot`).
3. BotFather пришлёт **токен** вида `123456:ABC...`. Никому его не показывай.

## 2. Создай репозиторий на GitHub
1. Зарегистрируйся на github.com.
2. Нажми **New repository**, назови `resell-bot`, выбери **Public** (так GitHub бесплатен без лимитов), нажми **Create**.

## 3. Загрузи файлы
1. **Add file → Upload files** → загрузи `bot.py` → **Commit changes**.
2. **Add file → Create new file**, в поле имени напиши ровно:
   `.github/workflows/bot.yml`
   Вставь туда содержимое файла `bot.yml` → **Commit changes**.

## 4. Добавь токен
**Settings → Secrets and variables → Actions → New repository secret**
- Name: `TELEGRAM_TOKEN`
- Secret: токен от BotFather

## 5. Запусти
1. Напиши своему боту в Telegram `/start` (первый, кто напишет, станет владельцем).
2. На GitHub: вкладка **Actions** → `resell-bot` → **Run workflow**.
3. Через минуту бот ответит. Напиши `/test` — через ~10 минут бот покажет, сколько объявлений нашёл.

Если в `/test` везде 0 или ошибки — скинь мне скрин, поправим.

## Команды
- `/price 30` — макс. цена
- `/add самокаты` — новая категория
- `/add игры ps5` — слово в категорию
- `/remove кроссовки` — удалить категорию
- `/list` — настройки
- `/discount 35` — на сколько % дешевле рынка
- `/city limassol` или `/city all`
- `/pause`, `/start`

Первые 1–2 дня бот собирает цены, поэтому находок будет мало — потом больше.
