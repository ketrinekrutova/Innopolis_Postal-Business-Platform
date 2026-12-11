# Сверка комплекта

| Подтверждённое расхождение | Почему важно | Что изменено |
| --- | --- | --- |
| [ЛР-2, начало аналитического отсчёта](https://github.com/okhovrin/Innopolis_Postal-Business-Platform/blob/50f5db4aa71f77406149450ece140aa61c68fa33/submissions/daminow/lr2/v-analytics.md#L7-L11) и [таймер подготовки](https://github.com/okhovrin/Innopolis_Postal-Business-Platform/blob/50f5db4aa71f77406149450ece140aa61c68fa33/submissions/daminow/lr2/b-states.md#L64-L66). | Отсчёт от Q.H исключает недопущенные попытки и время до коммита. Его нельзя применять к сквозной доступности из З-15. | В аналитике ЛР-2 явно названы обе точки отсчёта. Строки витрины по принятым заявкам сохраняют прежнюю семантику. |

## Проверки перед выпуском

| Контракт | Возможная ошибка | Что проверить |
| --- | --- | --- |
| [ЛР-3, время подтверждённой версии](https://github.com/daminow/Innopolis_Postal-Business-Platform/blob/1c111ba9d498c8dd712c63827f9943d26679d63c/submissions/daminow/lr3/docs/integration.md#L98-L104). | Старый блок мог показывать свежесть по времени GET, тогда опрос маскирует задержку подтверждения. Из спецификации нельзя установить, что legacy действительно так делал. | План З-17 использует updated_at для обеих строк. Перед выпуском проверяется старый компонент на двух GET без смены версии. |
| [ЛР-3, право на повтор](https://github.com/daminow/Innopolis_Postal-Business-Platform/blob/1c111ba9d498c8dd712c63827f9943d26679d63c/submissions/daminow/lr3/g-access-model.md#L21-L25) и [порядок приёма](https://github.com/daminow/Innopolis_Postal-Business-Platform/blob/1c111ba9d498c8dd712c63827f9943d26679d63c/submissions/daminow/lr3/g-access-model.md#L27-L31). | Если проверять аварийный флаг раньше поиска принятой команды, выключение приёма скрывает квитанцию уже принятого запроса. При этом прежний ключ не должен обходить отзыв права. | В З-15 отсечка новых команд применяется после проверки доступа и поиска принятого ключа. Для выпуска проверяются оба исхода. |
