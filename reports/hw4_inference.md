# Запуск инференса

Из корня репозитория в Python 3.11+:

```bash
pip install -r requirements.txt
python scripts/generate_dataset.py
python scripts/train_models.py
python scripts/serve.py
```

Команды создают датасет в `data/raw` и `data/processed` и модель в `artifacts/hw3`. Эти файлы не хранятся в Git. Обучение использует `data/llm_features.jsonl` и не требует API-ключа.

Сервер загружает модель и порог из `artifacts/hw3`; другую директорию можно указать через `MODEL_DIR`. По умолчанию сервер слушает `127.0.0.1:8000`; адрес и порт задаются через `HOST` и `PORT`. Доступность проверяется запросом `GET /health`.

Для анализа без заранее подготовленных признаков задайте `LLM_API_KEY` в окружении или `.env`. Отправьте HTTP POST `/predict` с JSON:

```json
{
  "provider": "PricingService",
  "consumer": "CheckoutService",
  "diff": "--- old\n+++ new\n-return price\n+return price * 1.2\n",
  "provider_old": "def total(price): return price",
  "provider_new": "def total(price): return price * 1.2",
  "consumer_code": "def checkout(price): return total(price) * 1.2"
}
```

Сохраните JSON в `request.json` и отправьте запрос:

```bash
curl -s -H 'Content-Type: application/json' --data-binary @request.json http://127.0.0.1:8000/predict
```

Ответ содержит `status`, `probability`, `threshold`, `warning` и `explanation`. При недостаточном контексте сервис возвращает `status=insufficient_context`, а вероятность и предупреждение равны `null`. При отсутствии ключа или ошибке LLM сервис возвращает 503. Один запрос обрабатывает одного потребителя; идентификаторы provider и consumer используются в ответе.

Для проверки без вызова LLM добавьте в запрос `semantic_features` с полями: `change_kind` (calculation/boundary/unit/ordering/status/default/other/unknown), `consumer_usage` (direct/derived/ignores/conditional/unknown), `possible_conflict` (yes/no/uncertain), `context_sufficient` (yes/no), `explanation` (строка). Признаки должны соответствовать переданному коду. Этот режим предназначен для воспроизведения и тестирования.

Для повторения нагрузочного теста запустите в другом терминале `python scripts/load_test.py`. Скрипт берёт первую пару из сгенерированного датасета и сохранённые признаки, вызывает HTTP-ручку и записывает результаты в `reports/hw4_load.json`. Параметры нагрузки доступны через `--help`. `python -m pytest -q` запускает проверки подготовки признаков и обработки ошибок.
