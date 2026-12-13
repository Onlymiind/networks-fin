# Диагностика Watchdog и NotesMetricsAbsent

`make verify-telemetry` проверяет два доступных источника метрик Notes,
состояние правил и наличие Watchdog в Alertmanager.

1. Посмотрите состояние pod и объекты мониторинга.

   ```bash
   kubectl -n monitoring get pods
   kubectl -n notes get servicemonitor,prometheusrule,endpointslice
   ```
2. Если метрик нет, проверьте метки сервиса Notes, путь `/metrics`, доступ
   из пространства имён `monitoring` к TCP 8080 и журналы Prometheus.
3. Если не приходит Watchdog, проверьте готовность Alertmanager и разрешение
   на TCP 9093. Пробросьте порт и откройте `http://localhost:9093`.

   ```bash
   kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-alertmanager 9093:9093
   ```

После исправления повторите `make verify-telemetry`.
