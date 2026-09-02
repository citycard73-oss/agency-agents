# tuya-energy — сбор данных и управление Wi-Fi реле учёта (РЕЛЕОН RV3 и др. Tuya)

Инструмент опрашивает Wi-Fi счётчики/реле контроля напряжения и тока через
**Tuya Cloud API**, складывает замеры в SQLite и умеет управлять реле.

Проверено на устройствах вида **РЕЛЕОН RV3.01.8.230.50** (Un 230 В AC 50/60 Гц,
In 50 А макс, Wi-Fi 2.4 ГГц, работает через Tuya Smart / Smart Life). Подойдёт
любому Tuya-счётчику, который отдаёт датапоинты `cur_voltage` / `cur_current` /
`cur_power` / `add_ele` или упакованный `phase_a`.

Что умеет:

- находит устройства в облаке и отбирает только счётчики (`devices --meters-only`);
- читает напряжение, ток, мощность, накопленную энергию, частоту, температуру,
  состояние реле (`status`);
- пишет замеры по расписанию в базу (`watch`), считает расход и стоимость (`report`);
- выгружает историю в CSV для Excel/Grafana (`export`);
- включает и выключает реле (`switch on|off`);
- показывает уставки защиты по напряжению/току, если прошивка их публикует (`protection`);
- следит за порогами и шлёт алерты в Telegram при просадке/скачке напряжения,
  перегрузке по току и пропаже связи (`watch`, `alerts`);
- собирает HTML-дашборд с графиками и таблицей событий (`dashboard`);
- умеет опрашивать счётчики **локально, без облака**, через tinytuya (`--local`).

## 1. Доступ к облаку Tuya

Ключи выдаются бесплатно на портале разработчика — приложение Smart Life при
этом продолжает работать как обычно.

1. Зарегистрируйся на <https://iot.tuya.com> и создай проект:
   **Cloud → Development → Create Cloud Project** (Development Method: *Smart Home*,
   регион дата-центра — тот же, что у аккаунта в приложении: для России/Европы это
   Central Europe).
2. На вкладке **Overview** скопируй `Access ID` и `Access Secret`.
3. Вкладка **Devices → Link App Account → Add App Account** — отсканируй QR-код
   из Smart Life (*Профиль → значок сканера*). После привязки все твои счётчики
   станут видны проекту. Там же видно `UID` аккаунта.
4. Вкладка **Service API** — убедись, что подключены `IoT Core` и
   `Authorization Token Management` (обычно включены по умолчанию,
   пробный период продлевается кнопкой в интерфейсе).

## 2. Установка

```bash
cd electrical/tuya-energy
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# заполни TUYA_ACCESS_ID / TUYA_ACCESS_SECRET / TUYA_REGION (и TUYA_UID при желании)
```

`.env` и файлы `*.db`/`*.csv` уже в `.gitignore` — ключи в репозиторий не попадут.

## 3. Использование

```bash
python -m tuya_energy.cli devices --meters-only     # найти счётчики
python -m tuya_energy.cli status all                # текущие показания
python -m tuya_energy.cli status "RV3" --raw        # все датапоинты как есть
python -m tuya_energy.cli watch all --interval 30   # писать замеры в базу + алерты
python -m tuya_energy.cli report --since 24h --price 6.5   # расход и стоимость
python -m tuya_energy.cli export --out readings.csv --since 7d
python -m tuya_energy.cli switch off "RV3 на DIN-рейку 2"  # выключить нагрузку
python -m tuya_energy.cli protection all            # уставки защиты
python -m tuya_energy.cli alerts --since 7d         # история событий
python -m tuya_energy.cli alerts --check            # разовая проверка порогов
python -m tuya_energy.cli dashboard --since 7d      # HTML-дашборд
python -m tuya_energy.cli status all --local        # опрос по локальной сети
```

`report`, `export`, `alerts` и `dashboard` читают только локальную базу —
ключи Tuya для них не нужны.

Устройство указывается либо `device_id`, либо частью имени из приложения
(регистр не важен): `"дом питание"`, `"rv3"`, `"RV3 на DIN-рейку 2"`.
Если под подстроку попадает несколько устройств, `switch` потребует `--yes` —
чтобы случайно не обесточить весь дом.

Пример вывода `status`:

```
Умный счетчик RV3 на DIN-рейку  [bfa1...c7]
  напряжение : 231.20 В
  ток        : 4.500 А
  мощность   : 1025.0 Вт
  энергия    : 123.540 кВт·ч
  реле       : ВКЛ
```

## 4. Карта щита

Файл [`../panel.toml`](../panel.toml) связывает счётчик с линией и задаёт
пороги. Устройство находится по `id` (точный `device_id`) либо по `match` —
куску имени из приложения; **более конкретные записи ставь выше**, иначе
«RV3 на DIN-рейку» перехватит «RV3 на DIN-рейку 2».

```toml
[defaults.limits]
voltage_min = 198     # ГОСТ 29322: 230 В −10 %
voltage_max = 253     # 230 В +10 %
offline_after = 600   # секунд тишины до алерта «счётчик не отвечает»

[[device]]
match = "ДОМ питание"
room = "Ввод"
line = "питание дома"
breaker = "C50"
[device.limits]
current_max = 45
power_max = 10000
```

После этого в отчётах, алертах и на дашборде вместо «Умный счетчик RV3 3»
будет «Ввод · питание дома». Путь можно задать флагом `--panel` или
переменной `TUYA_PANEL`.

## 5. Алерты

Правила считаются на каждом замере в `watch` (отключается флагом `--no-alerts`):

| Правило | Когда срабатывает | Уровень |
| --- | --- | --- |
| `voltage_low` | ниже `voltage_min`; глубже порога на 15 В — критично | warning / critical |
| `voltage_high` | выше `voltage_max`; выше порога на 15 В — критично | warning / critical |
| `current_high` | ток выше `current_max` линии | critical |
| `power_high` | мощность выше `power_max` | warning |
| `offline` | нет данных дольше `offline_after` | critical |

Повторы одного правила подавляются на 15 минут, а когда значение
возвращается в норму — приходит событие `*_recovered`. Всё пишется в таблицу
`alerts` той же базы и видно в `alerts` и на дашборде.

Уведомления в Telegram включаются двумя переменными в `.env`:

```bash
TELEGRAM_BOT_TOKEN=123456:AA...   # бот от @BotFather
TELEGRAM_CHAT_ID=123456789        # свой chat_id, например от @userinfobot
```

Без них алерты просто печатаются в консоль и остаются в базе.

## 6. Дашборд

```bash
python -m tuya_energy.cli dashboard --out dashboard.html --since 7d
```

Один самодостаточный HTML-файл: без CDN и сборки, графики — инлайновый SVG,
открывается с диска и на телефоне, тема следует системной. Внутри: плитки
(расход за период, мощность сейчас, счётчиков на связи, число тревог), по
каждой линии — напряжение с коридором допуска, мощность, расход по дням, и
таблица событий. При наведении — курсор с подсказкой значения.

Держать свежим — той же строкой в cron:

```cron
*/10 * * * * cd /opt/tuya-energy && .venv/bin/python -m tuya_energy.cli dashboard --out /var/www/html/dashboard.html --since 7d
```

## 7. Локальный опрос без облака

Резервный путь на случай, когда пропал интернет или Tuya ограничила запросы.
Нужен `local_key` каждого устройства — его достаёт `tinytuya` из твоего же
проекта на iot.tuya.com:

```bash
pip install tinytuya
python -m tinytuya wizard      # спросит Access ID/Secret, создаст devices.json
python -m tinytuya scan        # найдёт IP счётчиков в локальной сети

python -m tuya_energy.cli status all --local
python -m tuya_energy.cli watch all --local --interval 30
```

`devices.json` ищется в текущей папке; путь можно задать `--devices-json`
или переменной `TUYA_DEVICES_JSON`. Данные пишутся в ту же базу и попадают
в те же отчёты, алерты и дашборд.

## 8. Постоянный сбор данных

Раз в 30 секунд — разумный компромисс: Tuya ограничивает частоту запросов,
а суточный расход и просадки напряжения на такой сетке видны хорошо.

systemd (Linux, сервер/Raspberry Pi):

```ini
# /etc/systemd/system/tuya-energy.service
[Unit]
Description=Tuya energy meters collector
After=network-online.target

[Service]
WorkingDirectory=/opt/tuya-energy
EnvironmentFile=/opt/tuya-energy/.env
ExecStart=/opt/tuya-energy/.venv/bin/python -m tuya_energy.cli watch all --interval 30
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now tuya-energy
```

Либо один замер в минуту через cron:

```cron
* * * * * cd /opt/tuya-energy && .venv/bin/python -m tuya_energy.cli status all --save >/dev/null 2>&1
```

## 9. Как считаются величины

Tuya отдаёт целые числа, которые нужно делить на масштаб из спецификации
устройства (`/v1.0/devices/{id}/specifications`). Инструмент забирает
спецификацию один раз на устройство и кэширует её; если прошивка её не отдаёт,
применяются типовые множители (В ×0.1, мА ×0.001, Вт ×0.1, кВт·ч ×0.01).
Модели, которые пакуют фазу в base64 (`phase_a`), декодируются как
2 байта напряжения (0.1 В) + 3 байта тока (мА) + 3 байта мощности (Вт).

Расход за период в `report` — это разница накопленного счётчика энергии
(`energy_total`) между первым и последним замером окна, а не интеграл мощности:
так цифра совпадает с показаниями самого счётчика.

## 10. Структура

```
tuya_energy/
  config.py     — переменные окружения, регионы, .env
  client.py     — подпись запросов Tuya (HMAC-SHA256, схема v2), токен, эндпоинты
  meters.py     — датапоинты -> физические величины, декодер phase_a, уставки защиты
  storage.py    — SQLite: инвентарь устройств, замеры, алерты, агрегаты, экспорт CSV
  collector.py  — обнаружение, опрос, цикл watch с backoff, управление реле
  panel.py      — карта щита: линии, помещения, пороги (panel.toml)
  alerts.py     — правила порогов, подавление повторов, Telegram/консоль
  dashboard.py  — рендер HTML с инлайновыми SVG-графиками
  local.py      — опрос по локальной сети через tinytuya (devices.json)
  cli.py        — команды
tests/          — 67 офлайн-тестов (сеть не нужна)
```

Тесты:

```bash
python -m unittest discover -s tests -v
```

## 11. Альтернативы

- **Home Assistant** + интеграция *Tuya* (то же облако) или *LocalTuya* /
  *tuya-local* — если хочется единый интерфейс со всем умным домом,
  сценариями и историей из коробки.
- **Grafana** поверх этой же SQLite (плагин `frser-sqlite-datasource`) —
  если нужны длинные ряды и алерты сложнее пороговых.

Базовый режим здесь — облачный: не требует доступа в локальную сеть счётчиков
и работает с любого сервера; локальный (`--local`) включается одним флагом.
