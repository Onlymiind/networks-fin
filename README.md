# Локальный Kubernetes: Incus + OpenTofu + Ansible + K3s

## Цель и результат

Развернуть с нуля трёхузловой Kubernetes-стенд и проверить, что HTTPS-сервис заметок с PostgreSQL восстанавливает работу после отключения одного worker. OpenTofu создаёт VM и сеть, Ansible настраивает K3s, а Helm и kubectl разворачивают платформу из файлов репозитория.

Cilium применяет default-deny в namespace приложения и в выделенных namespaces платформы. Правила разрешают соединения, нужные для работы сервиса. Prometheus и Grafana показывают состояние нод, реплик и запросов. Оповещения отключены. CI проверяет код и манифесты, развёртывание запускается локально.

## Схема решения

```mermaid
flowchart LR
  Browser["Браузер"] -->|HTTPS 443| LB["ServiceLB на адресе control"]
  LB --> Traefik["Traefik · по pod на каждом worker"]
  Traefik --> Notes["Notes · по pod на каждом worker"]
  Notes -->|TLS 5432| DB["PostgreSQL · primary и 2 реплики"]
  DB --- PV["Локальный PV на каждой VM"]
  CA["cert-manager · локальный CA"] --> Traefik
  Prom["Prometheus на control"] -->|Метрики| Notes
  Prom -->|Метрики| DB
  Grafana["Grafana на control"] --> Prom
```

Incus создаёт мост `netlab0` с NAT, сам выбирает подсеть и выдаёт VM адреса через DHCP. OpenTofu считывает адреса для Ansible. `notes.lab.test` указывает на адрес `control`, поэтому при выключении worker входная точка остаётся доступной. Один control plane и один Incus-хост остаются точками отказа.

## Запуск с нуля

1. Пример установки базовых пакетов на Ubuntu 24.04:

   ```bash
   sudo apt-get update
   sudo apt-get install -y incus qemu-system-x86 ovmf docker.io python3 python3-venv git openssh-client curl
   sudo usermod -aG incus-admin,docker "$USER"
   ```

2. Установите OpenTofu 1.10.7, kubectl 1.34.x и Helm 3.19.2 в `PATH`. Для запуска также нужны Bash и Python 3.11–3.13. Bootstrap сам установит Ansible и Python-зависимости в `.venv`. [OpenTofu](https://opentofu.org/docs/intro/install/), [kubectl](https://kubernetes.io/docs/tasks/tools/), [Helm 3.19.2](https://github.com/helm/helm/releases/tag/v3.19.2)

3. Из корня репозитория запустите:

   ```bash
   bash scripts/bootstrap.sh
   export KUBECONFIG="$PWD/.local/kubeconfig"
   ```

   Bootstrap готовит SSH-ключ, создаёт три VM, устанавливает K3s и запускает `deploy.sh`. В конце он печатает `Ready: https://notes.lab.test` и адрес control plane. Полный журнал находится в `.local/bootstrap.log`. Для запуска достаточно локальной копии репозитория.

   В WSL2 с mirrored networking bootstrap вызывает `sudo nft`, чтобы исходящий трафик VM проходил через диапазон портов, выделенный WSL. В этом режиме на хосте нужны `sudo` и `nftables`.

Настройки VM находятся в `infra/tofu/terraform.tfvars`. При первом запуске скрипт копирует файл из `terraform.tfvars.example`, если файла ещё нет. Значения по умолчанию — 2 vCPU и 32 GiB диска на VM, 3 GiB RAM для `control` и по 1,5 GiB для workers. Путь к своему SSH-ключу можно передать через `LAB_SSH_KEY`.

## Проверка результата

### Кластер и HTTPS

```bash
kubectl get nodes -o wide
kubectl -n notes get pods -o wide
kubectl -n notes get deployment/notes cluster.postgresql.cnpg.io/notes-db certificate/notes-tls

control_ip=$(tofu -chdir=infra/tofu output -raw control_address)
kubectl -n cert-manager get secret lab-root-ca \
  -o go-template='{{ index .data "ca.crt" | base64decode }}' > .local/lab-ca.crt
curl --fail --cacert .local/lab-ca.crt --resolve "notes.lab.test:443:$control_ip" \
  https://notes.lab.test/readyz
```

Ожидаются три ноды `Ready`, два доступных pod приложения, три готовых экземпляра PostgreSQL и ответ `{"status":"ready"}`. Запрос проверяет HTTPS и подключение приложения к primary БД.

## Обновление и CI

После изменения приложения или манифестов запустите `bash scripts/deploy.sh` из корня проекта. При изменении инфраструктуры проверьте `tofu -chdir=infra/tofu plan` и повторите bootstrap.

При размещении репозитория на GitHub workflow запускает линтеры, тесты с PostgreSQL, проверки Ansible и OpenTofu, рендеринг Helm и валидацию схем, затем собирает образ. Результаты рендеринга сохраняются как артефакт. Доставку в кластер запускает оператор. [Workflow CI](.github/workflows/ci.yaml)
