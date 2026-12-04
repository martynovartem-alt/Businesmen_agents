#!/usr/bin/env bash
# Delivery test for legal answers (docs/LEGAL.md): a scheduled job with no model in the loop.
# Hermes sends whatever this script prints, as it is; when it prints nothing, nothing is sent.
#
#   run 1   prints a long text shaped like a legal answer, longer than one Telegram message
#   run 2   prints nothing
#   run 3   prints a short text, and says what a script can reach
#   run 4   fails on purpose, to show the warning Hermes posts when a script breaks
#   later   prints nothing
#
# Installed into $HERMES_HOME/scripts/ by the container's init step. It is a test, not the delivery
# itself: create the job with --repeat 6 and to the operator's own chat (docs/LEGAL.md).

# The run counter. The first place that can be written is used: next to this script, Hermes' cache, /tmp.
STATE=""
for dir in "$(dirname "$0")" "${HERMES_HOME:-/opt/data}/cache" "${TMPDIR:-/tmp}" /tmp; do
  if [ -d "$dir" ] && touch "$dir/.legal_delivery_test.count" 2>/dev/null; then STATE="$dir/.legal_delivery_test.count"; break; fi
done
if [ -z "$STATE" ]; then        # say so rather than stay silent; the job's --repeat keeps this to a few lines
  echo "Проверка доставки: скрипт запущен ($(id -un)), но счётчик запусков записать некуда. Тест не идёт."
  exit 0
fi
n=$(( $(cat "$STATE" 2>/dev/null || echo 0) + 1 ))
echo "$n" > "$STATE"

case "$n" in
1)
cat <<'EOF'
ПРОВЕРКА ДОСТАВКИ, запуск 1. Это тестовый текст, а не юридический ответ.

Коротко: договор аренды при продаже помещения сохраняется, новый собственник становится арендодателем на прежних условиях [1]. Пени за 18 дней просрочки: 2 428,09 ₽, а не 26 978,80 ₽.

Исходил из того, что:
- договор заключён 01.12.2024 на 5 лет и зарегистрирован;
- ставка 134 894 ₽ в месяц, пени 0,1% в день.

Почему
— Переход права собственности не основание менять или расторгать договор [1].
— Размер платы меняется по соглашению сторон, не чаще раза в год [2].
— 134 894 × 0,10 % × 18 дн. = 2 428,09.

Что делать
1. Закажи выписку из ЕГРН.
2. Ответь новому собственнику письменно.
3. Плати прежнюю ставку день в день.

Источники:
[1] п. 1 ст. 617 ГК РФ, ред. от 24.06.2025 (с изм. от 09.06.2026), открыто 05.12.2026
https://www.consultant.ru/document/cons_doc_LAW_9027/65133c40908cb965947edf8eafd73171328024f1/
[2] п. 3 ст. 614 ГК РФ, ред. от 24.06.2025 (с изм. от 09.06.2026), открыто 05.12.2026
https://www.consultant.ru/document/cons_doc_LAW_9027/2ec6e7b6721ee85b327cd48ef670410bb0cbb7f6/
[3] Постановление Правительства РФ от 25.04.2012 № 390 — утратил силу (отметка на странице)
https://www.consultant.ru/document/cons_doc_LAW_129263/

Не удалось проверить:
- Число 11,1 в ответе не взято из источника и не посчитано калькулятором.

Спорные места:
1. Проверяющий: не сказано, что без регистрации договор не действует против нового собственника.
Автор ответа: регистрация учтена в предположениях.

Проверь сам:
- выписку из ЕГРН: есть ли запись об аренде.

Здесь стоит заплатить юристу: на кону от 300 000 ₽.

Знаки, которые разметка может испортить:
подчёркивания: cons_doc_LAW_9027, stakes_rub, __init__
звёздочки: 2 * 3 = 6, *не курсив*, **не жирный**
скобки: [1], (п. 1), [не ссылка](https://example.com/a_b)
прочее: `код`, ~не зачёркнуто~, # не заголовок, > не цитата, a|b, {x}, a+b=c, 100%, №5, «кавычки», длинное тире —, короткое –, многоточие…

Строки для длины, чтобы текст не поместился в одно сообщение Telegram:
EOF
for i in $(seq -w 1 30); do
  echo "Строка $i из 30: арендатор обязан своевременно вносить плату за пользование имуществом, а арендодатель обязан передать его в исправном виде."
done
echo
echo "КОНЕЦ ПРОВЕРОЧНОГО ТЕКСТА. Если ты видишь эту строку, текст дошёл до конца."
;;
3)
echo "Проверка доставки, запуск 3. Короткое сообщение."
echo "Запуск 2 ничего не напечатал. Если между длинным текстом и этим сообщением ничего не пришло, пустой вывод не отправляется."
if out=$(secretary-ops legal-jobs --days 1 2>&1); then
  echo "Юридический инструмент из скрипта: доступен."
else
  echo "Юридический инструмент из скрипта: НЕ доступен. $(printf '%s' "$out" | tail -n 1 | cut -c1-200)"
fi
echo "Среда скрипта: пользователь $(id -un); настройки секретаря $([ -n "$SECRETARY_CONFIG" ] && echo видны || echo "не видны"); счётчик в $STATE."
;;
4)
echo "Проверка доставки, запуск 4: намеренная ошибка, чтобы увидеть предупреждение." >&2
exit 1
;;
esac
exit 0
