# Deploying on Coolify, and testing what is deployed

## 1. The resource

1. New resource, **Docker Compose**, from the GitHub repository, branch `main`, file `/docker-compose.yml`.
2. Domain: `https://<your domain>` on the service `web`, port 80. Remove any domain that Coolify suggests for `api` or
   `db`: everything goes through `web`.
3. Leave "Connect to predefined network" off. The services then see only each other.
4. Environment:

   | Variable | Value |
   |---|---|
   | `OPENAI_API_KEY`, `ADMIN_*`, `BCB_*`, `NEON_*` | yours |
   | `EVALUATOR_URL`, `EVALUATOR_KEY` | from the organizers' email |
   | `TEST_RUNNER_URL`, `TEST_RUNNER_KEY` | only for section 2, otherwise empty |
   | `POSTGRES_PASSWORD`, `PRIVACY_SECRET` | empty. The stack makes them on its first start and keeps them in the volume `secrets` |
   | `COOKIE_SECURE` | `true`, or leave it out |

5. Deploy. Then check from anywhere:

```bash
curl -i https://<your domain>/health          # 200 {"status":"ok"}
curl -i -X POST https://<your domain>/events  # 401, and no redirect
```

Register `https://<your domain>/events` as the backend address.

## 2. A test against the deployed version

A Test Runner on a laptop cannot be reached from the server. So a second one runs on the server, closed to the outside.

```bash
# on the server
API=$(docker ps --format '{{.Names}}' | grep '^api-')         # the api container of this resource
NET=$(docker inspect $API --format '{{range $n, $_ := .NetworkSettings.Networks}}{{$n}}{{"\n"}}{{end}}' | head -1)
docker run -d --name byte-city --network $NET -p 127.0.0.1:12027:12027 naim145/byte-city-test-runner

# on the laptop: its dashboard, through SSH
ssh -L 12028:127.0.0.1:12027 <user>@<server>                  # then open http://localhost:12028
```

In Coolify set `TEST_RUNNER_URL=http://byte-city:12027` and the key its dashboard shows, and restart. `api` writes one line
at startup for each city it can talk to. Play a problem, and read the cases in the portal.

Clean up afterwards: `docker rm -f byte-city`.

## 3. Before handing in

- `EVALUATOR_URL` and `EVALUATOR_KEY` are set, and the log of `api` says that the connection works.
- Auto-deploy is **off**, and the deployed commit is the last commit of `main`.
- The passwords are long and random: the site is public. A password changed in Coolify counts from the next restart, and
  ends the old sessions.
- The search for private data finds 0. From the laptop, with the names of the three containers:

```bash
ssh <user>@<server> "docker ps --format '{{.Names}}'"         # the names that start with api-, web- and db-
ssh <user>@<server> bash -s API WEB DB < scripts/check_private_logs.sh
```

- The laptop's Test Runner and `byte-city` are stopped.

## Stop, restart, recover

Use **Restart** in Coolify, or `docker restart $API`. Nothing is lost: the service asks the city for the events it missed,
continues unfinished work, and checks with the bank before it repeats a request.
