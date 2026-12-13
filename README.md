# Локальный Kubernetes на Incus

Цель стенда — развернуть сервис заметок по HTTPS и проверить его работу при
отказе одного рабочего узла. OpenTofu создаёт три виртуальные машины, Ansible
настраивает K3s, а Helm и kubectl разворачивают приложение и платформу.
Cilium разрешает только явно заданные соединения в изолированных пространствах имён.

## Схема

```mermaid
flowchart LR
  Browser["Браузер"] -->|HTTPS| LB["ServiceLB на control"]
  LB --> Ingress["Traefik · по pod на каждом рабочем узле"]
  Ingress --> App["Notes · по pod на каждом рабочем узле"]
  App -->|TLS| DB["PostgreSQL · основной экземпляр и две реплики"]
  DB --- Volumes["Локальный том на каждой ВМ"]
  CA["cert-manager · локальный УЦ"] --> Ingress
  Prom["Prometheus"] -->|Сбор метрик| App
  Prom -->|Сбор метрик| DB
  Prom --> Alertmanager
  Grafana --> Prom
```

Incus выбирает подсеть моста `netlab0` и выдаёт адреса по DHCP. Точка входа
`notes.lab.test` использует адрес `control`. Этот узел также размещает мониторинг.

## Запуск с нуля

Нужен Linux x86-64 с доступом к `/dev/kvm`, интернетом для загрузок и запасом
памяти сверх 6 ГиБ для трёх ВМ. На Ubuntu 24.04 установите базовые пакеты
и добавьте пользователя в группы Incus и Docker.

```bash
sudo apt-get update
sudo apt-get install -y incus qemu-system-x86 ovmf docker.io python3 python3-venv git openssh-client curl make shellcheck
sudo usermod -aG incus-admin,docker "$USER"
```

Войдите в новую сессию. Если Incus ещё не настроен, выполните `incus admin init --minimal`.
Проверьте `incus info` и `docker info`. Нужен Python 3.11–3.13. Установите
OpenTofu 1.10.7, kubectl 1.34.x и Helm 3.19.2. Остальные Python-зависимости
установит скрипт запуска. [OpenTofu](https://opentofu.org/docs/intro/install/),
[kubectl](https://kubernetes.io/docs/tasks/tools/),
[Helm](https://github.com/helm/helm/releases/tag/v3.19.2)

Запустите стенд и проверки из корня репозитория.

```bash
make up
make verify
```

Журнал запуска — `.local/bootstrap.log`. Параметры ВМ — `infra/tofu/terraform.tfvars`
(при первом запуске копируется пример). Свой SSH-ключ можно указать через
`LAB_SSH_KEY`. В WSL2 с `networkingMode=mirrored` нужны `sudo` и `nftables`
для настройки исходящего трафика ВМ.

## Проверки и демонстрация

`make verify` проверяет готовность трёх узлов, разрешённые и запрещённые сетевые
пути, запись и чтение заметки по HTTPS, метрики и доставку Watchdog в Alertmanager.
Для доступа из браузера получите запись для `hosts` и сертификат. Добавьте
строку в файл `hosts` (`/etc/hosts` в Linux) и импортируйте `.local/lab-ca.crt`
как доверенный корневой сертификат.

```bash
printf '%s notes.lab.test\n' "$(tofu -chdir=infra/tofu output -raw control_address)"
kubectl --kubeconfig .local/kubeconfig -n cert-manager get secret lab-root-ca \
  -o go-template='{{ index .data "ca.crt" | base64decode }}' > .local/lab-ca.crt
```

`make demo-failure` **выключает `worker1` на три минуты** и запускает его обратно.
Отчёт `artifacts/failover.json` содержит успешность запросов, доставку алерта
и результат проверки сохранности заметки. Чтобы сделать 99,5% обязательным
порогом для эксперимента, выполните `python3 -m scripts.failover --require-availability`.

### Запись демонстрации

[Видео-демонстрация](https://github.com/Onlymiind/networks-fin/blob/076bf5782614b533d1f595e416deb71b45068cfe/demonstration.mp4)

[Открыть видео (MP4)](./demonstration.mp4)

## Обновление и сопровождение

- Приложение и манифесты обновляет `bash scripts/deploy.sh`. Для изменений
  инфраструктуры проверьте `tofu -chdir=infra/tofu plan` и выполните `make up`.
- `make lint` проверяет исходники, `make idempotence` — повторяемость запуска,
  `make secrets` — историю Git. Для последней команды нужен Gitleaks 8.30.0.
  GitHub Actions проверяет проект и собирает образ. Доставку в кластер
  запускает оператор. [Gitleaks](https://github.com/gitleaks/gitleaks#installing),
  [CI](.github/workflows/ci.yaml)
- `make down` удаляет ВМ **вместе с данными**.

[Критерии и порядок защиты](docs/criteria.md) ·
[Решения по инфраструктуре](docs/adr/001-local-infrastructure.md) ·
[Сеть и TLS](docs/adr/002-network-and-tls.md) ·
[Восстановление и мониторинг](docs/adr/003-recovery-and-observability.md)

Диагностика алертов — [метрики](docs/runbooks/monitoring.md),
[ошибки Notes](docs/runbooks/notes-errors.md), [отказ узла](docs/runbooks/worker-failure.md).
