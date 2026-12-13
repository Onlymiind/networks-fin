# Диагностика NotesErrorBudgetBurn

Алерт срабатывает при высокой доле HTTP 5xx в окнах 5 минут и 1 час.

```bash
make verify-platform
kubectl -n notes get pods -o wide
kubectl -n notes logs deployment/notes --tail=100
kubectl -n notes get cluster.postgresql.cnpg.io notes-db
```

Если Notes потерял связь с БД, проверьте основной экземпляр и синхронные
реплики, ссылку на секрет приложения, монтирование сертификата и сетевую политику.
При регрессии верните рабочую ревизию и выполните `bash scripts/deploy.sh`.

После исправления повторите `make verify-platform`. Алерт может оставаться
активным, пока ошибки входят в часовое окно. Клиентские тайм-ауты
проверяйте отдельно, метрика 5xx учитывает только запросы, дошедшие до Notes.
