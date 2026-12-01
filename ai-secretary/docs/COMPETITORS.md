# Competitors around a branch

> **Status: parked.** The code and tests are in the repo, but the skill sits in `skills-p1/competitors` and the tool
> server is not in `config.yaml`, so the assistant does not have it. Reason: no working map key yet.
> To turn it on: move the skill folder to `skills/`, add the name to `tools/tests/test_cont_init.py`, add the
> `competitors` server and `mcp-competitors` to `config.yaml` (block in step 3 below), then follow the setup.

The owner asks «покажи конкурентов в километре от Центральной» and gets one message: places of the same
kind within the radius, nearest first, with distance, rating and a map link. It runs only on request.
Nothing is saved.

## What it can and cannot show

| Item | Source | Status |
|---|---|---|
| Name, distance, map link | Yandex Organization Search API | Yes |
| Rating and number of ratings | 2GIS Places API | Yes, labelled «рейтинг 2ГИС» |
| Yandex rating | none | No. Yandex's API does not return it |
| Prices (haircut, beard) | none | No. Neither free service returns prices |

Prices would need a paid scraping service or reading map pages with a browser, which the map services'
terms forbid. The report says «нет в бесплатных источниках» instead of guessing.

Either key works alone. With only Yandex there is no rating. With only 2GIS the list and the rating
both come from 2GIS and there are no map links.

Limits of the free tiers: Yandex gives 500 requests a day; one report uses 2 or 3. Yandex's free terms
do not allow storing its data, which is why the report is never written to the sheet. 2GIS gives a demo
key with a monthly request limit shown in its cabinet.

## Setup on the VM

### 1. Get the keys

- Yandex: open <https://developer.tech.yandex.ru/>, press "Подключить API", choose
  **"API Поиска по организациям"**, fill in the form. The key appears in the cabinet at once.
  The "JavaScript API и HTTP Геокодер" key is a different product and will not work here.
- 2GIS: open <https://platform.2gis.ru/>, register, create a demo key. It must cover the **Places API**.

Put the keys only into `.env` on the VM. Do not send them in a chat.

```bash
cd ~/Businesmen_agents/ai-secretary          # go to the project folder on the VM
nano .env                                    # add the two lines below, save with Ctrl+O, Enter, Ctrl+X
```

```
YANDEX_MAPS_API_KEY=<key from the Yandex cabinet>
DGIS_API_KEY=<key from the 2GIS cabinet>
```

### 2. Name the branches

```bash
nano data/local/client.yaml                  # add the block below at the top level (no indent on the first line)
```

```yaml
competitors:
  category: "барбершоп"
  default_radius_m: 1000
  branches:                                  # the name the owner uses -> full address with the city
    "<branch name>": "<city, street, house>"
  own_names: ["<how his own places are named on the map>"]
```

`own_names` keeps his own places out of the competitor list and shows the nearest one on a separate
line. One word of the brand is enough; letter case does not matter.

### 3. Add the tool server to the live Hermes config

`config.yaml` in the repo already has it, but a running install keeps its own copy.

```bash
nano data/hermes/config.yaml                 # make the two edits below
```

1. In `platform_toolsets:` → `telegram:` add `mcp-competitors` to the list.
2. Under `mcp_servers:` add, at the same indent as `creative:`:

```yaml
  competitors:
    command: /usr/local/bin/secretary-competitors-mcp
    env:
      SECRETARY_CONFIG: "${SECRETARY_CONFIG}"
      YANDEX_MAPS_API_KEY: "${YANDEX_MAPS_API_KEY}"
      DGIS_API_KEY: "${DGIS_API_KEY}"
    timeout: 90
```

### 4. Rebuild and start

```bash
git pull                                     # take the new code
docker compose up -d --build                 # rebuild the image and restart with the new .env
```

## Test tour

Run this before telling the owner about the skill. It calls both services with the real keys and
prints what they really return.

```bash
docker compose exec secretary secretary-ops competitors-probe --where "<branch name>" --radius 1000   # one test run with real keys
```

What to read in the output:

- `== Yandex ==` and `== 2GIS ==`: "address found: yes" and a number of places. `FAILED: ... HTTP 403`
  means the key is wrong or is for another product.
- `rating / review / price fields:` lists every field of that kind the service sent. Expected: `NONE`
  for Yandex and `reviews...` fields for 2GIS. If 2GIS shows `NONE`, the demo key does not include
  review statistics and the report will have no ratings.
- `== the report the owner would get ==`: the exact message. Check three places you know against the
  map by hand: are they there, is the distance believable, does the rating match the 2GIS app.
- `with a rating: N`: how many competitors got a rating. A low number with both keys working means the
  same shop is named differently in the two services; send me three such pairs and the matching rule
  can be loosened.

Then ask the assistant in Telegram: «покажи конкурентов в километре от <branch name>». The answer must
be the same text as the probe printed.

## How the rating is matched

The list comes from Yandex. A place gets a 2GIS rating only when a 2GIS place stands within 80 m and
one name contains the other (letters and digits only, case ignored). A wrong rating is worse than no
rating, so anything less certain shows «рейтинг: нет данных».

## Settings

| Key in `client.yaml` → `competitors` | Default | Meaning |
|---|---|---|
| `category` | `барбершоп` | What to search for |
| `default_radius_m` | `1000` | Radius when the owner names none |
| `max_radius_m` | `5000` | Largest radius allowed |
| `max_results` | `15` | Lines in the report; the rest is counted in one line |
| `branches` | empty | Branch name → address |
| `own_names` | empty | Names of his own places on the map |

After changing `client.yaml`: `docker compose restart`.
