# Spec 0001 — Simulatore demo esteso per il forecasting del carico

| | |
|---|---|
| Stato | **Implementata** (`feature/simulator-v2`) |
| Data | 2026-12-24 |
| Ambito | `backend/app/ingestion/sources/demo/`, nuovi dataset meteo, bootstrap della demo |
| Fuori ambito | modello di ML, MLOps, stack tecnico (spec successiva) |

## 1. Contesto e obiettivo

La fase successiva del progetto è un **modello di ML in produzione** con questo perimetro:

- **target:** carico elettrico orario del **totale Italia** (`zone = ITALIA`);
- **contesto:** previsione **day-ahead**. Ogni giorno D alle **10:00 Europe/Rome**, prima della chiusura
  dell'MGP delle 12:00, il modello prevede le 24 ore di D+1, con orizzonte da 14 a 38 ore;
- **regola anti-leakage:** in addestramento le feature si costruiscono solo con i dati disponibili alle
  10:00 di D, esattamente come in produzione;
- **feature previste:** lag del carico (48 h, 168 h, statistiche di D−1), temperatura **prevista** pesata
  sulle zone, calendario (ora, giorno della settimana, giorno dell'anno, festività, ponti, periodi
  speciali);
- **cutoff dei dati con margine:** le feature del carico usano solo dati fino alla **fine di D−1**
  (mezzanotte di D, Europe/Rome), cioè almeno 10 ore prima della previsione. Così i normali ritardi di
  pubblicazione e gran parte degli incidenti (§8) non tolgono input al modello. Il valore dell'ultima ora
  osservata (09:00 di D) è escluso di proposito: troppo fragile per il guadagno che darebbe. Il cutoff è un
  parametro unico per addestramento e produzione; i casi residui di dati mancanti saranno gestiti da una
  politica esplicita nella fase ML;
- **benchmark:** la previsione del carico già presente (`forecast_load_mw`, in stile Terna) e la baseline
  "stessa ora della settimana precedente".

Il simulatore attuale non basta: non genera temperatura né festività, ha 30 giorni di storico e i suoi
drift agiscono direttamente sul carico. Questa spec definisce il simulatore esteso. È il "mondo" su cui il
modello verrà addestrato e monitorato, quindi deve contenere relazioni causali da imparare e cambiamenti
di cui il monitoraggio si deve accorgere.

## 2. Principi (invariati)

1. **Funzione pura di (seed, tempo).** Ogni valore dipende solo dal seed e dal timestamp (per le previsioni
   meteo anche dall'istante di emissione). Nessuno stato: generare tre anni in blocco o un'ora alla volta
   produce gli stessi dati.
2. **Stessa pipeline dei dati reali.** I nuovi dataset entrano da `run_pipeline` (extract → transform →
   validate → upsert) e sono registrati in `registry.py`, come quelli Terna. Nessun modulo a valle sa che
   i dati sono simulati.
3. **Tempo in UTC nel DB.** Il calendario si calcola in Europe/Rome, gestendo i giorni di 23 e 25 ore del
   cambio d'ora.
4. **Verità a terra esposta.** Ogni drift e ogni incidente sui dati è elencabile via API, per verificare che
   il monitoraggio li rilevi.

## 3. Bootstrap: storico iniziale

| Parametro | Oggi | Nuovo default |
|---|---|---|
| `DEMO_HISTORY_DAYS` | 30 | **1095** (3 anni) |

- Lo storico finisce all'ora corrente, come oggi, e viene generato **a blocchi di 30 giorni**, per tenere
  limitata la memoria e poter mostrare l'avanzamento.
- Il WebSocket pubblica `bootstrap_progress` (`{"step": "history", "done": 12, "total": 37}`) e la dashboard
  mostra una fase "preparazione in corso". Nella fase ML si aggiungeranno gli step di addestramento e
  valutazione.
- **Versione del simulatore:** `app_settings.demo` registra `simulator_version`. Se i dati nello schema
  `demo` sono stati generati da una versione diversa, all'avvio la demo viene **rigenerata
  automaticamente**, per non mescolare dati incoerenti.
- **Obiettivo di prestazioni:** bootstrap completo in meno di 60 s sulla macchina di sviluppo. Se l'upsert
  in batch non basta per le previsioni meteo, che sono il volume maggiore, si valuta `COPY` in una tabella
  di staging seguito da un merge.
- **Misurato in implementazione:** con `COPY` + merge il bootstrap è sceso da 232 s a circa 73–90 s su
  PostgreSQL locale e circa 110–120 s in Docker su Windows. Il limite è la scrittura su disco del database (le
  previsioni meteo, ~920.000 righe con tre indici). L'obiettivo dei 60 s non è raggiunto; la barra di
  avanzamento rende l'attesa accettabile, ed eseguire le pipeline in parallelo non ha dato benefici in Docker.

Volumi stimati su 3 anni:

| Tabella | Righe |
|---|---|
| `load` (8 zone) | ~210.000 |
| `generation` (6 fonti) | ~158.000 |
| `weather_observation` (7 punti) | ~184.000 |
| `weather_forecast` (7 punti × 2 emissioni/giorno × 60 h) | ~920.000 |

## 4. Calendario italiano

Nuovo modulo di dominio `app/domain/calendar_it.py`, **condiviso** dal simulatore e, in futuro, dal
feature engineering. Non è specifico della sorgente: vale anche per i dati reali.

| Tipo | Giorni | Effetto sul carico (indicativo) |
|---|---|---|
| Festività nazionali | 1/1, 6/1, Pasqua, Lunedì dell'Angelo, 25/4, 1/5, 2/6, 15/8, 1/11, 8/12, 25/12, 26/12 | profilo domenicale |
| Ponti | lunedì prima di una festività di martedì, venerdì dopo una festività di giovedì | −6/−10% nelle ore lavorative |
| Agosto | circa 8–24 agosto, massimo attorno a Ferragosto | fino a −15%, più forte al NORD (industria) |
| Natale–Epifania | 24/12–6/1 nei giorni feriali | −8/−12% |

- Pasqua si calcola con l'algoritmo gregoriano (computus); nessuna data fissata a mano.
- Funzioni esposte: `is_holiday(date)`, `day_type(date)` (feriale, sabato, festivo, ponte),
  `special_period(date)`; le versioni vettoriali lavorano su un `DatetimeIndex`.
- Le patronali locali sono fuori ambito.

## 5. Meteo

### 5.1 Punti meteo

Una città rappresentativa per ogni zona di mercato. Si possono combinare più città per zona senza toccare
il resto.

| Zona | Città | Media annua °C | Gennaio | Luglio |
|---|---|---|---|---|
| NORD | Milano | 13,5 | 3 | 24,5 |
| CNOR | Firenze | 15 | 6 | 25,5 |
| CSUD | Roma | 16 | 8 | 25 |
| SUD | Bari | 16,5 | 9 | 25,5 |
| CALA | Reggio Calabria | 18,5 | 12 | 27 |
| SICI | Palermo | 18,5 | 12 | 26,5 |
| SARD | Cagliari | 17,5 | 10,5 | 26 |

I valori climatologici sono **indicativi** e vanno tarati in fase di verifica (§9). La temperatura
"nazionale" (media pesata) **non** si genera: è una scelta di feature engineering della fase ML.

### 5.2 Temperatura osservata

Per ogni punto, ora per ora:

```
T(t) = clima(giorno dell'anno) + ciclo giornaliero(ora, stagione) + anomalia(t) + drift climatico(t)
```

- **clima:** sinusoide annuale tra le medie di gennaio e luglio della tabella;
- **ciclo giornaliero:** minimo all'alba e massimo nel primo pomeriggio. L'escursione è maggiore d'estate
  e nell'entroterra (es. Milano e Firenze più di Palermo);
- **anomalia:** rumore liscio su scala di 3–7 giorni (fronti, anticicloni), con una **componente nazionale
  condivisa** (circa 70%) e una locale, perché le zone vicine si muovono insieme;
- **drift climatico:** ondate di calore e di freddo (§7).

### 5.3 Previsioni meteo con data di emissione

Per evitare il leakage, ogni previsione meteo porta l'istante in cui è stata emessa e quello in cui è
diventata disponibile.

- **Emissioni:** 2 al giorno, alle **00 e 12 UTC**, disponibili **5 ore dopo** (05 e 17 UTC);
- **orizzonte:** 60 ore, sufficienti perché l'emissione disponibile alle 10:00 di D copra tutto D+1 anche
  nei giorni del cambio d'ora;
- **errore** (previsto − osservato):
  - deviazione standard che cresce con l'anticipo *L*, indicativamente da 0,6 °C a 0 h fino a circa 2,4 °C
    a 60 h;
  - correlato lungo l'orizzonte (niente salti da un'ora all'altra) e in parte condiviso tra i punti;
  - in media nullo, salvo i drift di degrado (§7).
- **Funzione pura** di (seed, istante di emissione, timestamp, punto).

### 5.4 Nuove tabelle

Esistono in entrambi gli schemi (`demo`, `public`); migrazione `0003`.

| Tabella | Chiave | Colonne |
|---|---|---|
| `weather_observation` | `(ts, zone)` | `temperature_c` |
| `weather_forecast` | `(issued_at, ts, zone)` | `available_at`, `temperature_c` |

Indici su `ts` e su `available_at`. La validazione aggiunge: temperatura tra −30 e 50 °C e
`available_at > issued_at`.

La query anti-leakage della fase ML sarà sempre "ultima emissione con `available_at` ≤ istante della
previsione".

In modalità **dati reali** questi dataset non hanno ancora una sorgente (servirà un provider meteo, es.
Open-Meteo, con un archivio di previsioni storiche): è un punto aperto, non bloccante.

## 6. Nuovo modello del carico

Il carico di ogni zona viene ricostruito come prodotto di effetti espliciti:

```
carico_z(t) = base_z × livello(t)
            × profilo(ora, tipo di giorno, stagione)      calendario (§4)
            × (1 + effetto_termico_z(t))                  temperatura osservata (§5.2)
            − fotovoltaico_sui_tetti_z(t)                 irraggiamento e capacità installata
            × (1 + rumore_z(t))
```

- **Effetto termico:** usa una temperatura "efficace" che tiene conto dell'inerzia degli edifici (media
  esponenziale con costante di circa 24 h, calcolata su una finestra fissa di 96 h per restare una funzione
  pura).
  - raffrescamento: `β_c × max(0, T_eff − 22 °C)`, con β_c di circa 2,5–3,5% per °C;
  - riscaldamento: `β_h × max(0, 15 °C − T_eff)`, con β_h di circa 0,7–1% per °C (in Italia il
    riscaldamento elettrico è limitato);
  - in più una piccola componente istantanea sulle ore pomeridiane.
- **Fotovoltaico sui tetti** (*behind the meter*): riduce il carico misurato nelle ore di sole. Usa la
  stessa nuvolosità della generazione solare, così che le due serie restino coerenti. La capacità installata
  cresce con un trend lento; i drift possono farla salire a gradini.
- **Rumore:** resta quello attuale, liscio più bianco, ma ridotto, perché parte della variabilità ora è
  spiegata da meteo e calendario.
- **Totale ITALIA:** resta la somma delle zone.

**Taratura indicativa** del totale Italia:

| Grandezza | Valore |
|---|---|
| media annua | 33–36 GW |
| picchi estivi nelle ondate di calore | 52–58 GW |
| minimi notturni festivi (Pasqua, Ferragosto) | 18–22 GW |

**Previsione del carico stile Terna** (`forecast_load_mw`): stessa colonna, semantica ora esplicita.

- È la previsione **day-ahead** emessa in D per D+1. Si calcola con lo stesso modello del carico usando la
  **temperatura prevista** dell'emissione disponibile alle 10:00 di D, senza rumore, più un proprio bias
  ed errore.
- Così il suo errore è correlato all'errore meteo, come nella realtà.
- Errore percentuale medio atteso intorno al 2–3%, con cui il modello dovrà confrontarsi.

La **generazione per fonte** mantiene la logica attuale (il termoelettrico chiude il bilancio); la
nuvolosità diventa condivisa con il fotovoltaico sui tetti.

## 7. Drift: tre famiglie

Il modello a regimi attuale (blocchi settimanali con probabilità di evento, rampa improvvisa o graduale)
diventa **un processo indipendente per famiglia**. Ogni evento riporta `family`, `kind`
(`sudden`/`gradual`), `onset`, `ramp_hours`, l'eventuale `duration_hours` (per gli eventi temporanei) e i
parametri.

| Famiglia | Esempi | Cosa vede il modello | Risposta attesa del monitoraggio |
|---|---|---|---|
| **covariate** (meteo) | ondata di calore (+3/+8 °C per 5–15 giorni); ondata di freddo; spostamento del clima medio | feature fuori dal range di addestramento, relazione invariata | allarme di drift sulle feature; non sempre serve re-training |
| **concept** (relazione) | sensibilità al caldo +20/+60% (più condizionatori); gradino del fotovoltaico sui tetti; livello del carico ±5/±12% (economia); profilo settimanale diverso (lavoro da remoto) | stesse feature, carico diverso | errore che cresce, poi **re-training** |
| **forecast** (meteo previsto) | deviazione dell'errore ×1,5–3; bias +1/+2 °C | feature meno affidabili | allarme sulla qualità della previsione meteo; revisione delle feature |

Restano i drift attuali sul lato offerta (solare, eolico, idro) e sulla volatilità, e il bias della
previsione stile Terna.

**Frequenze iniziali** da tarare in verifica, perché in 3 anni ci siano più eventi di ogni famiglia senza
che il mondo cambi di continuo:

| Famiglia | Blocco | Probabilità | Eventi attesi in 3 anni |
|---|---|---|---|
| covariate | 7 giorni | 0,12 | ~19 (temporanei) |
| concept | 7 giorni | 0,06 | ~9 |
| forecast | 14 giorni | 0,08 | ~6 |

**Evento manuale (per le presentazioni).** Con la cadenza a 10 s una settimana simulata dura 28 minuti,
quindi un drift di concept capita in media ogni poche ore di demo. Dalla dashboard si potrà **innescare un
evento** di una famiglia a scelta, che parte dall'ora simulata corrente.

- Gli eventi manuali sono salvati (tabella `demo_drift_overrides` nello schema `demo`) e il simulatore li
  somma a quelli casuali.
- I dati restano quindi funzione di (seed, tempo, eventi manuali), riproducibili.
- Il reset li cancella.

`GET /api/demo/drift-events` aggiunge `family` e `duration_hours` ed elenca anche gli eventi manuali.

## 8. Qualità dei dati e orologio simulato

**Orologio simulato.** `sim_now` = ultima ora generata + 1 h, esposto in `/api/status`. Gli eventi
"alle 10:00" della fase ML scattano quando l'orologio simulato attraversa le 10:00 Europe/Rome.

**Disponibilità.** Il carico dell'ora *h* è pubblicato in *h + 1*. Le previsioni meteo seguono
`available_at`.

**Incidenti sui dati,** attivi di default con tassi bassi e disattivabili (`DEMO_DATA_INCIDENTS=false`):

| Incidente | Frequenza indicativa | Effetto |
|---|---|---|
| ritardo di pubblicazione | ~2% dei giorni | 1–6 ore arrivano fino a 24 h dopo |
| buco | ~0,5% dei giorni | 1–3 ore di una zona non arrivano mai |
| valore anomalo | ~0,05% delle ore | picco ×1,3–2 oppure zero in una zona |
| valore bloccato | raro | stessa misura ripetuta per 3–12 ore |

- Per raccogliere i dati in ritardo, ogni tick **riestrae le ultime 24 ore**. È economico perché l'upsert è
  idempotente, ed è anche la pratica reale di "rolling re-ingest".
- Gli incidenti sono elencati come verità a terra (`GET /api/demo/data-incidents?from=&to=`).
- Il totale ITALIA si calcola sulle zone pubblicate, quindi risente dei buchi, come succederebbe nella realtà.

## 9. Verifica

**Test automatici** (`tests/ingestion/`):

- determinismo e indipendenza dalla finestra richiesta, per tutti i dataset (incluse le previsioni meteo);
- calendario: date di Pasqua note, festività, ponti, giorni di 23/25 ore;
- errore meteo che cresce con l'anticipo; nessuna previsione con `available_at` ≤ `issued_at`;
- relazione temperatura-carico: correlazione positiva d'estate e carico festivo inferiore al feriale;
- famiglie di drift: frequenze nell'intervallo atteso; eventi manuali inclusi e riproducibili;
- incidenti: un'ora in ritardo non è presente prima della sua pubblicazione;
- coerenza dello schema `demo` e migrazione `0003` (test `db`).

**Report di taratura** (`backend/scripts/simulator_report.py`, strumento di sviluppo): genera 3 anni con un
seed, stampa le statistiche della §6 e salva grafici PNG fuori dal repository. Contenuto: anno tipo, una
settimana estiva e una invernale, carico rispetto alla temperatura, errore meteo per anticipo, timeline dei
drift. Serve a rivedere insieme i dati prima di passare al ML.

## 10. Impatto sul resto del sistema

- **Registry:** nuovi dataset `weather_observation` e `weather_forecast` (solo demo per ora).
- **Catalogo della dashboard:** nuovo dataset "Temperatura" (media, minima e massima per zona). Basta una
  voce nel catalogo, senza codice nel frontend.
- **Frontend:**
  - fase "preparazione in corso" con l'avanzamento del bootstrap;
  - pulsante "Innesca drift" nel pannello demo;
  - `sim_now` nell'indicatore dell'ora simulata.
- **Configurazione** (`.env.example`): `DEMO_HISTORY_DAYS=1095`, `DEMO_DATA_INCIDENTS`, probabilità per
  famiglia di drift (sostituiscono `DEMO_DRIFT_PROBABILITY`).
- **Rottura di compatibilità:** i dati demo esistenti vengono rigenerati alla prima esecuzione (§3). Lo
  schema `public` non è toccato.

## 11. Piano di consegna

Un branch `feature/simulator-v2`, con commit atomici:

1. `feat(domain)`: calendario italiano con test;
2. `feat(ingestion)`: modello meteo (osservato e previsto) e nuove sorgenti demo;
3. `feat(db)`: migrazione 0003 con le tabelle meteo e `demo_drift_overrides`;
4. `feat(ingestion)`: nuovo modello del carico (termico, calendario, fotovoltaico sui tetti) e previsione
   stile Terna;
5. `feat(ingestion)`: famiglie di drift ed eventi manuali;
6. `feat(ingestion)`: incidenti sui dati e rolling re-ingest;
7. `feat(api)`: bootstrap a blocchi con avanzamento, versione del simulatore, `sim_now`, nuovi endpoint;
8. `feat(frontend)`: avanzamento del bootstrap, innesco drift, dataset temperatura;
9. `docs`: README e report di taratura.

## 12. Decisioni prese

Tutte le proposte sono state approvate.

| # | Domanda | Decisione |
|---|---|---|
| 1 | Punti meteo: una città per zona o più città? | una per zona (7 punti) |
| 2 | Storico di default | 3 anni |
| 3 | Incidenti sui dati attivi di default? | sì, a tassi bassi |
| 4 | Evento di drift manuale dalla dashboard | sì |
| 5 | Emissioni meteo | 00 e 12 UTC, disponibili dopo 5 h, orizzonte 60 h |
| 6 | Dati di carico usabili dal modello | solo fino alla fine di D−1 (cutoff con margine, §1) |
