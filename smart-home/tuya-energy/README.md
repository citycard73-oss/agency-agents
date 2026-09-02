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
- показывает уставки защиты по напряжению/току, если прошивка их публикует (`protection`).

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
cd smart-home/tuya-energy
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
python -m tuya_energy.cli watch all --interval 30   # писать замеры в базу
python -m tuya_energy.cli report --since 24h --price 6.5   # расход и стоимость
python -m tuya_energy.cli export --out readings.csv --since 7d
python -m tuya_energy.cli switch off "RV3 на DIN-рейку 2"  # выключить нагрузку
python -m tuya_energy.cli protection all            # уставки защиты
```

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

## 4. Постоянный сбор данных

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

## 5. Как считаются величины

Tuya отдаёт целые числа, которые нужно делить на масштаб из спецификации
устройства (`/v1.0/devices/{id}/specifications`). Инструмент забирает
спецификацию один раз на устройство и кэширует её; если прошивка её не отдаёт,
применяются типовые множители (В ×0.1, мА ×0.001, Вт ×0.1, кВт·ч ×0.01).
Модели, которые пакуют фазу в base64 (`phase_a`), декодируются как
2 байта напряжения (0.1 В) + 3 байта тока (мА) + 3 байта мощности (Вт).

Расход за период в `report` — это разница накопленного счётчика энергии
(`energy_total`) между первым и последним замером окна, а не интеграл мощности:
так цифра совпадает с показаниями самого счётчика.

## 6. Структура

```
tuya_energy/
  config.py     — переменные окружения, регионы, .env
  client.py     — подпись запросов Tuya (HMAC-SHA256, схема v2), токен, эндпоинты
  meters.py     — датапоинты -> физические величины, декодер phase_a, уставки защиты
  storage.py    — SQLite: инвентарь устройств, замеры, агрегаты, экспорт CSV
  collector.py  — обнаружение, опрос, цикл watch с backoff, управление реле
  cli.py        — команды
tests/          — 30 офлайн-тестов (сеть не нужна)
```

Тесты:

```bash
python -m unittest discover -s tests -v
```

## 7. Альтернативы, если облако не устраивает

- **Home Assistant** + интеграция *Tuya* (то же облако) или *LocalTuya* /
  *tuya-local* — опрос по локальной сети, нужен `local_key` устройства
  (берётся из того же проекта на iot.tuya.com).
- **tinytuya** — python-библиотека для локального опроса без облака;
  плюс — работает при пропаже интернета, минус — нужен `local_key`
  и устройство должно быть в одной подсети.

Этот инструмент сознательно сделан на облаке: не требует доступа в локальную
сеть счётчиков и работает с любого сервера.
