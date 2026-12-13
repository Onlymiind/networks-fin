# Диагностика LabNodeNotReady

```bash
kubectl get nodes -o wide
kubectl -n notes get pods -o wide
incus --project networks-lab list
```

1. Уточните, идёт ли демонстрация отказа. Если узел должен работать, а ВМ
   остановлена, запустите её в настроенном проекте Incus.
2. Если ВМ работает, проверьте внутри неё `systemctl status k3s-agent`,
   журнал `journalctl -u k3s-agent --since '-10 min'` и связь с `control`
   по TCP 6443.
3. Если БД не восстановилась, проверьте `kubectl -n notes get cluster.postgresql.cnpg.io notes-db`
   и журнал оператора CloudNativePG. Сохраните PVC, чтобы не потерять данные.

После возврата узла дождитесь `Ready`, выполните `make verify` и проверьте,
что алерт снят в Alertmanager.
