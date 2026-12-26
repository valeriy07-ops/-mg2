# Перекуп

## Запуск
1. Python 3.10+, Tesseract OCR с языками `rus` и `eng` (Windows: сборка UB Mannheim).
2. `pip install -r requirements.txt` (для `"browser": true` ещё `playwright install chromium`).
3. Проверка без игры: `python main.py --demo`, затем «Поисковик» → «Тест» → `sample.png`.
4. Обычный запуск: `python main.py`, в «Настройках» укажите `source.url` (можно с `{server}`).

Если Tesseract не найден, впишите полный путь в `tesseract_cmd`.

## Структура
main.py (интерфейс и оверлей), provider.py (сайт), scanner.py (захват, OCR, поиск), db.py (SQLite), config.py (настройки и селекторы).

## Настройка под сайт
- JSON: `mode: "json"`, `items_path`, `fields`.
- HTML: `mode: "html"`, `row`, `selectors` (формат `css@атрибут`).

## Замечания
- Игру запускайте в оконном режиме без рамки, иначе оверлей может быть не виден.
- Память игры не читается и ввод в игру не отправляется, но перед использованием проверьте правила вашего сервера об оверлеях.
- Смена `interval_min` действует после перезапуска.
