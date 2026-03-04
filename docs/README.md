# iDFace (Control iD) – Controle de Acesso para Eventos (Local + Cloud Sync)

Este pacote entrega um sistema **offline‑first** para eventos com múltiplos **Control iD iDFace** na mesma LAN:

- **API Local (FastAPI)**: recebe eventos do **Monitor** (PUSH) dos iDFace e grava no **PostgreSQL local**.
- **Worker Outbox**: sincroniza para a **Railway** quando houver internet (com retry).
- **Carga de participantes via CSV**: cadastra usuários (CPF como `registration`) + envia fotos para os iDFace.
- **Dashboard Local**: painel HTML simples com contagens por device e “presentes agora” (`IN - OUT`).

---

## 1) Estrutura do ZIP

- `docker-compose.yml` → Postgres local + API local + Worker outbox
- `local_api/` → FastAPI local (recebe monitor + dashboard + scripts)
- `cloud_api/` → FastAPI cloud (Railway) para receber ingestão
- `docs/README.md` → este guia
- **Sugestão**: criar uma pasta `data/` ao lado do compose para CSV/fotos/relatórios

---

## 2) Subir o ambiente local

Na raiz do projeto, crie um `.env`:

```bash
CLOUD_INGEST_URL=https://SEU-PROJETO.railway.app/ingest/access-events
CLOUD_API_KEY=troque-por-uma-chave

IDFACE_LOGIN=admin
IDFACE_PASSWORD=admin
```

Suba:

```bash
docker compose up -d --build
```

A API local ficará em:

- `http://IP_DO_SERVIDOR:8000`

---

## 3) Banco de dados (versão final)

O banco local é criado automaticamente no startup via `Base.metadata.create_all()`.

### Tabelas principais
- `devices` → lista de iDFace + direção (`IN` ou `OUT`)
- `attendees` → participantes (CPF como `registration`) + `photo_path` + `idface_user_id` (ponte)
- `enrollments` → status de cadastro por device (ok/error/pending)
- `access_event_map` → mapeamento `(event_code, log_type_id) => GRANTED/DENIED`
- `access_events` → eventos normalizados (GRANTED/DENIED) + dedupe por `(device_id, access_log_id)`
- `access_photos` → fotos do acesso (se você habilitar)
- `outbox` → fila de sincronização para cloud

---

## 4) Cadastrar os 6 iDFace (devices)

O ingest resolve o device pelo **IP de origem** do POST do iDFace.  
Então cadastre cada iDFace com o IP real e a direção:

- iDFace na ENTRADA → `direction='IN'`
- iDFace na SAÍDA → `direction='OUT'`

Exemplo (no Postgres local):

```sql
insert into devices (name, ip, direction) values
('Entrada 1', '192.168.10.11', 'IN'),
('Entrada 2', '192.168.10.12', 'IN'),
('Entrada 3', '192.168.10.13', 'IN'),
('Saída 1',   '192.168.10.21', 'OUT'),
('Saída 2',   '192.168.10.22', 'OUT'),
('Saída 3',   '192.168.10.23', 'OUT');
```

---

## 5) CSV de participantes

Formato esperado:

- `registration` = **CPF (11 dígitos, só números)**
- `name`
- `photo_path` = caminho no container (use `/data/...` se você montar `./data:/data`)
- `doc` (opcional)

Exemplo:

```csv
registration,name,photo_path,doc
12345678900,Ana Souza,/data/photos/ana.jpg,12345678900
98765432100,Carlos Lima,/data/photos/carlos.png,98765432100
```

---

## 6) Dry-run (valida CSV e fotos sem tocar nos iDFace)

Recomendado antes do cadastro real:

```bash
docker compose exec api python -m app.sync_csv   --csv /data/participants.csv   --dry-run   --validate-faces   --validation-report /data/reports/validation_report.csv
```

Gera: `/data/reports/validation_report.csv`

---

## 7) Carga real nos iDFace

Primeira carga completa:

```bash
docker compose exec api python -m app.sync_csv   --csv /data/participants.csv   --validate-faces   --report /data/reports/enrollments_report.csv
```

Reprocessar apenas quem falhou (somente faltantes):

```bash
docker compose exec api python -m app.sync_csv   --csv /data/participants.csv   --only-missing   --validate-faces   --report /data/reports/enrollments_report.csv
```

### Resume (sem CSV)
Depois que `attendees.photo_path` estiver preenchido:

```bash
docker compose exec api python -m app.sync_csv --resume --validate-faces
```

> Importante: quando um cadastro dá OK em um device, o sistema salva `attendees.idface_user_id`.  
> Isso permite resolver o `attendee_id` via CPF quando o Monitor envia somente `user_id`.

---

## 8) Configurar o Monitor nos iDFace (PUSH)

Configure em **cada iDFace** para enviar para o servidor local:

- DAO/logs: `http://IP_DO_SERVIDOR:8000/api/notifications/dao`
- Alive:    `http://IP_DO_SERVIDOR:8000/api/notifications/device_is_alive`
- Foto (opcional): `http://IP_DO_SERVIDOR:8000/api/notifications/access_photo`

---

## 9) Garantir GRANTED/DENIED (mapeamento)

O payload `dao` traz `event` (event_code) e `log_type_id`.  
Para o sistema ficar **100% consistente** (`GRANTED`/`DENIED`), preencha a tabela `access_event_map`.

Fluxo recomendado:

1) Faça alguns testes (acesso liberado e negado).
2) Veja quais `(event_code, log_type_id)` aparecem no `access_events`.
3) Cadastre o map:

```sql
insert into access_event_map(event_code, log_type_id, result)
values (12, -1, 'GRANTED')
on conflict do nothing;
```

Sem mapeamento, o fallback é **DENIED** (conservador).

---

## 10) Dashboard local

Abra:

- `http://IP_DO_SERVIDOR:8000/static/dashboard.html`

Endpoint JSON:

- `GET /dashboard/stats`

“Presentes agora” = soma por CPF de `IN - OUT`, considerando **somente** `result='GRANTED'`.

---

## 11) Sync Cloud (Railway)

O `worker` envia itens de `outbox` para:

- `CLOUD_INGEST_URL` (ex.: `https://...railway.app/ingest/access-events`)
- com `Authorization: Bearer <CLOUD_API_KEY>` (se você configurar chave)

### Deploy do cloud na Railway
Pasta `cloud_api/` contém um FastAPI simples com:

- `POST /ingest/access-events` → grava no banco da Railway (Postgres)

Variáveis na Railway:
- `DATABASE_URL` (Postgres da Railway)
- `CLOUD_API_KEY` (igual ao local)

---

## 12) Resumo no terminal

```bash
docker compose exec api python -m app.report_summary
```

---

## Dica rápida de operação (evento)
- Rode `--dry-run` para limpar fotos ruins.
- Rode a carga real e depois `--only-missing` até zerar erros.
- Preencha `access_event_map` nos primeiros minutos de teste para o dashboard bater perfeito.
