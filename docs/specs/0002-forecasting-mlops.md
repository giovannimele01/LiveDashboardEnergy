# Spec 0002 — Previsione day-ahead del carico e MLOps

| | |
|---|---|
| Stato | **Implementata** (fasi A–F, v0.4.0); esiti nei §15–17. Guida operativa: [docs/ml.md](../ml.md) |
| Data | 2026-12-26 |
| Ambito | previsione del carico Italia, ciclo di vita del modello, monitoraggio, velocità della demo |
| Fuori ambito | dati Terna reali per il ML, sorgente meteo reale, intervallo di previsione P10–P90 (fase successiva) |

## 1. Contesto e obiettivo

Il simulatore esteso (spec 0001) produce un "mondo" con meteo, calendario, drift e incidenti sui dati.
Questa spec definisce il **modello di previsione in produzione** che vive in quel mondo e tutto ciò che
serve a gestirlo nel tempo:

- **previsione** del carico, una volta al giorno, con regole anti-leakage;
- **ciclo di vita:** addestramento, registro dei modelli, promozione e rollback;
- **monitoraggio:** prestazioni, qualità degli input, data drift e concept drift;
- **verifica del monitoraggio:** gli allarmi si confrontano con i drift veri del simulatore.

Come per l'ingestion, l'architettura deve restare riutilizzabile in un contesto aziendale: il codice ML
non sa che i dati sono simulati e legge solo dal database.

## 2. Perimetro del problema

| Elemento | Decisione |
|---|---|
| Target | carico orario del **totale Italia** (`load`, `zone = ITALIA`, `total_load_mw`) |
| Momento della decisione | ogni giorno D alle **10:00 Europe/Rome**, prima della chiusura dell'MGP delle 12:00 |
| Orizzonte | tutte le ore locali di **D+1** (23 o 25 nei giorni del cambio d'ora), da 14 a 38 ore |
| Output | previsione puntuale in MW per ora; intervallo P10–P90 in una fase successiva |
| Cutoff dei dati di carico | solo dati fino alla **fine di D−1** (mezzanotte di D, Europe/Rome) |
| Previsioni meteo | solo le emissioni con `available_at` ≤ momento della decisione |
| Modalità | ML attivo **solo con i dati demo** (in modalità reale manca una sorgente meteo) |
| Variabile `forecast_load_mw` | **ignorata** dal ML: né feature né benchmark. Resta nel DB e nei KPI esistenti |

**Regola anti-leakage.** Per ogni giorno storico il training ricostruisce esattamente le informazioni
disponibili alle 10:00 del giorno prima, con lo stesso codice usato in produzione (§4).

## 3. Benchmark e criterio di successo

**Benchmark esterno unico: "settimana precedente"** (*seasonal naive*). Per ogni ora di D+1 si prende
il carico effettivo della stessa ora locale di 7 giorni prima (D−6, già disponibile al cutoff). Se quel
valore manca si usa la stessa ora di 14 giorni prima. Il benchmark:

- è calcolato e salvato al momento della decisione, accanto alla previsione del modello (§9);
- fa da **ripiego** in produzione quando il modello non è disponibile (§6).

Sui 3 anni simulati il suo MAPE è **5,6–6,0%** (seed 42, 7, 123).

**Metriche.**

- Principale: **MAPE** sulle ore di D+1.
- Secondarie: errore medio assoluto in MW, errore sul picco giornaliero, errore del giorno peggiore.
- **Skill** rispetto al benchmark: `1 − MAPE_modello / MAPE_settimana_precedente`, sulle stesse ore.

**Criterio di successo** (sul backtest e poi in esercizio):

| Livello | Skill | MAPE indicativo | Ruolo |
|---|---|---|---|
| accettabile | ≥ 30% | ≤ ~4% | soglia minima; in esercizio, sotto il 30% a 28 giorni scatta l'allarme di prestazioni e il retraining (§8.1) |
| obiettivo | ~40% | ≤ ~3,6% | traguardo per leggere e comunicare i risultati (report, dashboard); non fa scattare nulla |

Il limite inferiore pratico è l'errore delle previsioni meteo, che nessun modello può eliminare.
L'obiettivo era al 45%, stimato prima dei dati; la fase A ha misurato il limite di questo mondo simulato
(~42%) e l'ha riportato al 40% (§15).

**Confronto interno:** ogni nuovo modello (challenger) si confronta con il modello in uso (champion), §7.

## 4. Feature e dataset point-in-time

### 4.1 Un esempio per ogni ora prevista

Un **unico modello** prevede tutte le ore: ogni ora di D+1 è una riga con le proprie feature. I lag
partono da 48 ore, quindi nessuna previsione usa un'altra previsione (niente metodo ricorsivo). I lag si
calcolano sulla **stessa ora locale**, così il cambio d'ora non sfasa i profili.

| Gruppo | Feature | Note |
|---|---|---|
| Calendario | ora locale, giorno della settimana, giorno dell'anno, tipo di giorno di D+1 (feriale, ponte, sabato, festivo), intensità di agosto, periodo natalizio | da `app/domain/calendar_it.py` |
| Calendario dei lag | tipo di giorno di D−1 e di D−6 | dice al modello quando un lag cade su una festività |
| Carico | stessa ora di D−1 (lag 48 h), stessa ora di D−6 (lag 168 h), media, massimo e minimo di D−1, media degli ultimi 7 giorni (D−7…D−1) | solo dati fino alla fine di D−1 |
| Meteo previsto | temperatura pesata all'ora prevista, media pesata delle 24 ore precedenti all'ora prevista (inerzia termica), massima prevista di D+1 | ultima emissione disponibile alle 10:00 di D |
| Meteo osservato | temperatura media pesata di D−1 | dalle osservazioni |

**Temperatura pesata.** Media delle 7 zone pesata con la **quota di carico di ciascuna zona** nella
finestra di training. I pesi si calcolano dai dati, non sono scritti nel codice, e vengono salvati con il
modello, così training e produzione usano gli stessi.

**Join point-in-time con le previsioni meteo.** Per ogni momento di decisione si prende, per ogni zona e
ora, la previsione dell'emissione più recente con `available_at` ≤ decisione. Alle 10:00 di D è
l'emissione delle 00 UTC di D, che copre D+1 con anticipi da 22 a 47 ore (dentro l'orizzonte di 60 ore).
La query è SQL esplicito in un repository (`DISTINCT ON`).

### 4.2 Target relativo a un livello recente

Il modello prevede il **carico relativo**: `carico / livello`, dove il livello è la media degli ultimi 7
giorni completi (D−7…D−1). Anche i lag del carico entrano relativi allo stesso livello; la previsione
torna in MW moltiplicando per il livello.

Motivo: gli alberi non estrapolano. Se dopo un drift il livello del carico cambia in modo permanente, il
target relativo lo assorbe subito, senza aspettare un retraining. Nel backtest (§10) si confronta con il
target in MW e si tiene la versione migliore. Il livello di D−1 da solo è l'alternativa da provare.
Esito della fase A (§15): i due livelli si equivalgono e battono il target in MW; resta il livello a 7
giorni, più stabile quando D−1 è festivo.

### 4.3 Un solo codice per training e produzione

Il modulo `app/ml/features.py` costruisce le feature a partire da un **momento di decisione** e dai dati
letti fino a quel momento. Il training lo chiama per ogni giorno storico, la produzione una volta al
giorno. Questo elimina la causa più comune di training-serving skew (feature calcolate in due modi).

## 5. Qualità dei dati

### 5.1 Al momento della previsione

Prima di prevedere si controllano gli input di carico (D−1, D−6, D−7…D−1) con regole generiche:

| Controllo | Regola (tarata in fase A, §15) |
|---|---|
| ora mancante | nessun valore per l'ora |
| valore nullo | carico ≤ 0 |
| valore bloccato | stesso valore esatto dell'ora precedente (la prima ora della serie è il valore vero) |
| valore anomalo | picco isolato: scarto > 8% dalla media dell'ora precedente e successiva, e maggiore di quello delle ore vicine |

Le regole guardano al massimo un'ora avanti: per le ore di D−1 l'ora successiva (al più le 00:00 di D) è
già pubblicata alle 10:00, quindi la verifica non usa informazioni ignote al momento della decisione.

- Le ore mancanti o scartate vengono **stimate**: stessa ora della settimana precedente, riscalata con il
  rapporto tra le medie delle ore valide dei due giorni.
- Se le ore stimate superano una soglia (es. 6 ore di D−1), la previsione esce comunque ma è marcata
  **"degradata"**, con l'elenco dei problemi.
- Se il modello non è disponibile (nessun champion, errore di caricamento, feature meteo assenti), si
  pubblica la **settimana precedente** come previsione, marcata **"ripiego"**.

### 5.2 Nello storico di addestramento

Buchi, valori anomali e bloccati restano nel DB anche dopo il re-ingest. Il training applica le stesse
regole del §5.1 e **esclude** le righe il cui target o i cui input sono sospetti (non li stima).

L'elenco degli incidenti del simulatore **non** è usato dal codice ML. Serve solo a misurare a posteriori
quanto bene le regole trovano gli incidenti (precisione e richiamo, §10).

**Limite noto.** Nello storico i dati in ritardo sono già arrivati, mentre in produzione alle 10:00
possono mancare. Il modello non vede input stimati in training. Il peso del problema si misura
confrontando l'errore delle previsioni degradate con quello delle altre.

## 6. Modello

- **XGBoost**, un unico modello globale con l'ora come feature (§4.1).
- **Finestra di training mobile di 2 anni** (730 giorni), così dopo un drift permanente il modello
  dimentica il mondo vecchio.
- **Iperparametri fissi**, scelti con una piccola griglia nel backtest della fase A; Optuna resta
  un'evoluzione possibile.
- Con ~17.500 righe l'addestramento dura pochi secondi, compatibile con la demo veloce (§11).
- Ogni modello salva con sé: pesi delle zone, elenco e ordine delle feature, definizione del target,
  finestra di training, versione del codice.

## 7. Ciclo di vita

### 7.1 Orologio dei dati

I job ML seguono l'**orologio dei dati**, non quello di sistema: `sim_now` in demo, l'ora reale in
produzione. Dopo ogni tick riuscito il servizio ML controlla se è stato **superato** un evento (non se è
esattamente l'ora giusta), così funziona anche quando un tick avanza di più ore.

| Evento | Quando | Azione |
|---|---|---|
| Previsione | passate le 10:00 locali di D, nessuna previsione per D+1 | controlli qualità → feature → champion → `load_forecasts` |
| Valutazione | passate 24 h dalla fine di D+1 (tempo per i dati in ritardo) | errori del giorno, skill, aggiornamento del monitoraggio delle prestazioni |
| Controllo data drift | ogni giorno, sulla finestra degli ultimi 7 giorni | KS sulle feature (§8.3) |
| Retraining | ogni 7 giorni simulati (dopo la previsione del lunedì) o su allarme di concept drift o prestazioni | addestra un challenger e valuta la promozione (§7.2) |

Se l'orologio salta più giorni (sistema fermo), si prevede solo per il giorno corrente: i giorni persi
restano senza previsione, non si creano previsioni "live" a posteriori.

### 7.2 Champion, challenger e promozione

Il confronto deve essere onesto: un challenger addestrato fino a oggi ha già visto le ultime 4
settimane. Per questo il challenger si valuta con un **backtest walk-forward con riaddestramento
settimanale** sulle ultime 4 settimane:

1. per ciascuna delle 4 settimane si addestra la stessa ricetta sui 2 anni che terminano all'inizio di
   quella settimana e si prevedono i suoi giorni, con feature point-in-time;
2. si confronta il MAPE ottenuto con quello delle **previsioni reali del champion** sugli stessi giorni,
   già salvate in `load_forecasts`;
3. se il challenger è migliore (e ha skill ≥ 0 rispetto alla settimana precedente), la ricetta viene
   addestrata sulla finestra completa fino a oggi e **promossa**.

Le settimane successive a un drift entrano nei riaddestramenti del walk-forward, quindi il beneficio di un
retraining dopo un concept drift si vede nel confronto.

- **Primo modello:** promosso se batte la settimana precedente; se la skill è sotto il 30% viene segnalato.
- **Promozione automatica**, sempre registrata (`ml_runs`, MLflow) e notificata via WebSocket.
- **Rollback manuale:** dalla dashboard o dall'API si può riportare come champion una versione precedente.

Scelte fatte in fase D2:

- **Quando:** ogni 7 giorni di dati dall'ultimo addestramento, oppure a un nuovo allarme di Page-Hinkley o
  di skill dopo di esso, ma non prima di 3 giorni dall'ultimo addestramento (niente retraining a raffica).
- **Thread separato:** un retraining dura 20–40 s, più di un giorno simulato alla velocità massima. Gira
  in un thread suo, così la previsione giornaliera continua con il champion in uso e nessun giorno salta.
- **Ogni challenger è registrato** in MLflow, anche se scartato (tag `status` = `promoted` o `rejected`), con
  le metriche del confronto: la storia mostra anche i tentativi falliti e il motivo.
- **Dopo un rollback manuale** le promozioni automatiche si sospendono per 7 giorni di dati: i retraining
  continuano e vengono registrati, ma non sostituiscono la scelta fatta a mano.

Scelte fatte in fase E (pagina "Previsione"):

- **Due schede** nell'intestazione, Dashboard e Previsione, con la scheda attiva nell'indirizzo
  (`#previsione`). La pagina è caricata a richiesta: la libreria dei grafici (Recharts) non pesa sulla
  dashboard.
- **Drift veri come linee di inizio**, non come fasce: i drift durano settimane e le fasce sovrapposte
  coprivano tutto il grafico. Solo le famiglie che cambiano il carico; i drift dell'offerta rinnovabile
  compaiono nell'elenco con "nessun allarme atteso".
- **Aggiornamento live:** ogni evento ML (`forecast_issued`, `model_trained`, `model_promoted`,
  `ml_alert`) e ogni nuovo dato ricaricano le query della pagina, al massimo una volta ogni 3 secondi;
  `ml_progress` mostra l'avanzamento di addestramento e retraining.
- **Nessun calcolo nel frontend:** errori, skill, allarmi e attribuzioni arrivano dall'API; la pagina
  li rimodella soltanto. Una tabella con i dati dei grafici è sempre disponibile.

### 7.3 Storico iniziale delle previsioni (backfill)

Dopo il bootstrap dei dati, il primo addestramento usa la stessa procedura del §7.2 sulle ultime
**8 settimane**: un modello per settimana, ognuno addestrato solo con i dati precedenti. Le previsioni
ottenute vanno in `load_forecasts` marcate **backfill**, così la dashboard non parte vuota e i numeri sono
onesti. L'ultimo modello diventa il primo champion se batte la settimana precedente.

Scelte fatte in fase C:

- L'addestramento parte **dopo** la generazione dei dati, in un thread separato, e annuncia il suo
  avanzamento con un evento proprio (`ml_progress`, step `training` e `backfill`) invece di allungare la
  schermata di bootstrap: la dashboard è usabile subito, la pagina "Previsione" mostrerà l'avanzamento.
- Parte anche su una demo già esistente senza champion (es. dopo l'aggiornamento del backend) e, se il
  registry non risponde, riprova dopo un minuto.
- Durante l'addestramento (circa un minuto) l'orologio dei dati avanza: i giorni passati nel frattempo
  vengono previsti con il nuovo modello e marcati **backfill**, perché quel modello non li ha visti.
- Le righe del backfill hanno `model = "backfill"`: i modelli settimanali non vengono registrati, solo
  l'ultimo.

### 7.4 Un "mondo" demo per volta

Un reset della demo crea dati nuovi: i modelli addestrati sul mondo precedente non valgono più. Ogni
mondo ha un identificativo (`world_id`, in `app_settings.demo`, cambia a ogni reset). Esperimento e
modello registrato in MLflow si chiamano con il `world_id`; le tabelle ML vengono svuotate dal reset,
mentre in MLflow i vecchi mondi restano consultabili come storia.

## 8. Monitoraggio

Tre livelli. Ogni controllo è salvato in `ml_checks` con valore e soglia; un **allarme** scatta quando la
condizione comincia (non era presente nei 7 giorni precedenti): una condizione che dura dà un solo
allarme. Gli allarmi sono mostrati nella pagina "Previsione" e notificati via WebSocket (`ml_alert`).

### 8.1 Prestazioni

Calcolate a ogni valutazione giornaliera (§7.1):

- MAPE e skill mobili a **7 e 28 giorni**, per il modello e per la settimana precedente;
- allarme di **prestazioni** se la skill a 28 giorni scende sotto la soglia accettabile (30%).

### 8.2 Qualità degli input

A ogni previsione: ore mancanti, nulle, bloccate, anomale, stimate (§5.1). Allarme se la previsione è
degradata o di ripiego.

### 8.3 Data drift: Kolmogorov-Smirnov

- **Feature controllate:** temperatura prevista pesata, carico relativo di D−1, errore delle previsioni
  meteo (previsto meno osservato, disponibile quando arrivano le osservazioni).
- **Stagionalità tolta prima del test:** si confronta l'**anomalia**, cioè il valore meno la media della
  stessa ora del giorno e dello stesso periodo dell'anno (la settimana con le due vicine per lato) nella
  finestra di training. Un luglio normale o un pomeriggio normale non danno allarme, un'ondata di caldo sì.
  Con la sola settimana le medie si basano su 14 valori e le anomalie del riferimento risultano più
  strette di quelle nuove: la statistica cresce senza drift.
- **Finestre:** ultimi 7 giorni contro la distribuzione delle anomalie nella finestra di training del
  champion.
- **Soglia sulla statistica D** (distanza massima tra le due distribuzioni), non sul p-value, che con
  migliaia di punti segnala anche differenze irrilevanti. Soglie per feature al 99° percentile dei giorni
  senza drift veri (§16). Calcolata con numpy: non serve scipy.
- Gli allarmi di data drift sono **informativi**: non fanno partire un retraining.

### 8.4 Concept drift

Si vede solo dagli errori, quando arrivano i valori effettivi:

- **skill mobile a 28 giorni** (§8.1);
- test sequenziale **Page-Hinkley** sull'errore percentuale giornaliero del modello, che segnala presto
  uno spostamento persistente dell'errore. Dopo un allarme il test riparte, con il nuovo livello di errore
  come riferimento. Parametri (tolleranza e soglia) configurabili, tarati in fase D (§16).

Un allarme di concept drift o di prestazioni fa partire un **retraining** (§7.2).

### 8.5 Verifica del monitoraggio con la verità a terra

Solo in demo, un servizio confronta gli allarmi con i drift veri del simulatore
(`/api/monitoring/detection`) e calcola per famiglia: drift rilevati, **ritardo di rilevamento**, **falsi
allarmi**. La verità a terra serve solo a valutare il monitoraggio a posteriori: non entra mai negli
allarmi, nel retraining o nella promozione (in un contesto reale è sconosciuta). Nella pagina "Previsione"
la vista è **opzionale**, spenta per default: la dashboard si presenta come in esercizio e il confronto con
i drift veri si attiva a richiesta. Un allarme è attribuito al drift di carico iniziato più di recente;
uno senza drift vicini è un falso allarme. Attese:

| Famiglia di drift vero | Rilevamento atteso |
|---|---|
| covariate (ondate di caldo o freddo, clima) | KS sulla temperatura |
| forecast (previsioni meteo peggiori) | KS sull'errore meteo; possibile calo di prestazioni anche per il benchmark |
| concept (relazione carico-meteo-calendario) | Page-Hinkley e skill, quindi retraining |
| supply (rinnovabili, volatilità) | **nessun allarme**: non tocca il carico, serve a misurare i falsi allarmi |

Il codice ML non usa mai questa verità a terra per decidere: il confronto vive in un servizio separato.

## 9. Stack e componenti

| Componente | Scelta |
|---|---|
| Modello | **XGBoost** (build solo CPU, API nativa: scikit-learn non serve), pandas e numpy |
| Tracciamento esperimenti e registro modelli | **MLflow**: container dedicato, metadati in un database `mlflow` sullo stesso Postgres (creato all'avvio se manca), file dei modelli serviti dal server MLflow (`--serve-artifacts`) su un volume Docker. Champion e challenger sono *alias* del modello registrato |
| Client MLflow nel backend | `mlflow-skinny`, dietro un'interfaccia `ModelRegistry` nostra, così i test usano un registro finto o locale |
| Orchestrazione | **APScheduler** già presente più l'orologio dei dati; job tracciati in `ml_runs` |
| Feature | SQL esplicito nei repository + trasformazioni pandas in `app/ml/features.py` |
| Previsioni in produzione | **batch**: tabella `load_forecasts`, letta dall'API |
| Monitoraggio | **nostro**: statistica KS e Page-Hinkley scritti da noi con numpy, tabelle Postgres, pagina della dashboard, WebSocket |
| Validazione dati | lo schema di validazione già presente, esteso ai controlli del §5 |

Scartati per ora: Airflow, Prefect, Dagster (infrastruttura sproporzionata), Feast, model server
(BentoML, Seldon), Evidently e NannyML (nulla in più rispetto al monitoraggio nostro, dipendenze pesanti),
Prometheus e Grafana (metriche di sistema, non di modello).

### 9.1 Dove gira

Il ML gira **nello stesso processo del backend** (opzione A): un job dopo ogni tick, con un proprio lock,
che avvisa la dashboard direttamente sul WebSocket. Un worker separato è un'evoluzione prevista: il codice
ML non dipende dalle API e comunica solo tramite DB e MLflow, quindi basterebbe avviarlo in un altro
container e aggiungere la notifica via Postgres `LISTEN/NOTIFY`.

### 9.2 Organizzazione del codice

> Struttura prevista in fase di progetto. Quella effettiva differisce nei nomi (il monitoraggio è un solo
> modulo `app/ml/monitoring.py`, i servizi sono `forecast.py`, `monitoring.py` e `retraining.py`, la
> verifica con la verità a terra è `app/ml/detection.py`): la mappa aggiornata è nella
> [guida](../ml.md#code-map).

Quasi tutto il codice ML sta in `app/ml/`:

```
app/ml/
├── data.py           # input della previsione (dal DB o da frame con la stessa forma)
├── profiles.py       # profili giornalieri: lag alla stessa ora locale
├── features.py       # feature point-in-time e benchmark "settimana precedente" (§4)
├── quality.py        # controlli e stima delle ore mancanti (§5)
├── model.py          # XGBoost + target relativo + metadati del modello
├── metrics.py        # MAPE, MAE, picco, giorno peggiore, skill
├── backtest.py       # walk-forward con riaddestramento settimanale (§7.2, §7.3)
├── registry.py       # interfaccia ModelRegistry + implementazione MLflow
├── monitoring/       # performance.py, ks.py, page_hinkley.py
├── jobs.py           # previsione, valutazione, controlli, retraining, promozione
└── cli.py            # es. `python -m app.ml.cli backtest --weeks 8`
```

Fuori da `app/ml/` restano solo i punti di aggancio, secondo le convenzioni del progetto:

- `db/models.py` e la migrazione 0004: le tabelle (§9.3);
- `db/repositories/` e `db/sql/`: query dei dati di input, delle previsioni e del monitoraggio;
- `services/forecasting.py`: collega i job ML al tick e al notifier; `services/drift_detection.py` per il
  confronto con la verità a terra (§8.5);
- `api/routers/forecast.py` e gli schemi; la pagina del frontend.

**Regole di dipendenza:** `app/ml` non importa nulla da `api` né da `ingestion`; non sa che i dati sono
simulati. L'API legge le previsioni dal DB e non carica modelli.

### 9.3 Tabelle (migrazione 0004)

| Tabella | Contenuto |
|---|---|
| `ml_runs` | id, tipo (training, previsione, valutazione, controllo drift, promozione, rollback), inizio, fine, esito, errore, versione del modello, parametri e metriche principali |
| `load_forecasts` | chiave (`issued_at`, `ts`, `model`); `model` è una versione del modello oppure `naive`; previsione in MW, tipo (`live`, `backfill`, `fallback`), flag degradata e note di qualità |
| `ml_daily_scores` (0005) | per giorno previsto: modello, ore valutate, MAPE del modello e del benchmark, MAE, errore sul picco, skill |
| `ml_checks` (0005) | per giorno e controllo: famiglia, valore, soglia, condizione presente (`alert`), nuovo allarme (`raised`), dettagli. Gli allarmi sono le righe con `raised` |

Le tabelle si creano in ogni schema, come le altre, anche se per ora sono usate solo in `demo`. Il reset
della demo le svuota.

## 10. Verifica

**Test automatici** (`tests/ml/`, CI senza server MLflow):

- **anti-leakage:** modificare dati successivi al cutoff, o previsioni meteo con `available_at` successivo
  alla decisione, non cambia le feature;
- giorni di 23 e 25 ore; lag sulla stessa ora locale;
- regole di qualità e stima delle ore mancanti; previsione degradata e di ripiego;
- target relativo: andata e ritorno in MW;
- KS con anomalie stagionali, Page-Hinkley su serie con un salto noto;
- logica di promozione e rollback con un registro finto;
- integrazione su PostgreSQL (`db`): migrazione 0004, scrittura e lettura delle previsioni, un ciclo
  completo previsione → valutazione → retraining.

**Report di backtest** (`backend/scripts/forecast_report.py`, strumento di sviluppo, come il report del
simulatore): su più seed calcola

- MAPE e skill del modello rispetto alla settimana precedente (criterio del §3);
- target relativo contro target in MW, livello a 7 giorni contro D−1;
- precisione e richiamo delle regole di qualità rispetto agli incidenti veri;
- ritardo e falsi allarmi del monitoraggio rispetto ai drift veri (§8.5);
- grafici salvati fuori dal repository.

Se il criterio di successo non è raggiunto, se ne discute prima di passare alla fase B.

## 11. Velocità della demo: 1 ora simulata al secondo

Per le presentazioni si aggiunge l'opzione **"1 s (presentazione)"** alle cadenze attuali (10 s, 1 min,
1 h, 1 giorno); il default resta 10 s.

- La cadenza diventa una **velocità** (ore simulate per secondo reale). Il tick parte ogni ~3 secondi e
  fa avanzare **tutte le ore maturate** nel frattempo (3 a 1 h/s), con il costo di un tick normale. Se un
  tick tarda, il successivo recupera senza accumulare arretrato.
- La dashboard aggiorna le query al massimo ogni ~3 secondi.
- A questa velocità: una previsione ogni 24 secondi, un retraining programmato ogni ~2,8 minuti.

## 12. Impatto sul resto del sistema

- **Docker Compose:** nuovo servizio `mlflow` (immagine con versione fissata, interfaccia su
  `localhost:5000`); variabile `MLFLOW_TRACKING_URI` per il backend.
- **Dipendenze del backend:** `xgboost-cpu` (fase A), `mlflow-skinny` (fase C).
- **API:**

  | Metodo | Path | Contenuto |
  |---|---|---|
  | GET | `/api/forecast?from=&to=` | effettivo, previsione, settimana precedente, tipo e flag per ora |
  | GET | `/api/forecast/scores?from=&to=` | metriche giornaliere e mobili (7 e 28 giorni) |
  | GET | `/api/models` | versioni, champion attuale, storia delle promozioni |
  | POST | `/api/models/{version}/promote` | rollback manuale a una versione precedente |
  | GET | `/api/monitoring/checks`, `/api/monitoring/alerts` | controlli e allarmi |
  | GET | `/api/monitoring/detection` | allarmi contro drift veri (solo demo) |

- **WebSocket:** nuovi eventi `forecast_issued`, `model_promoted`, `ml_alert`.
- **Frontend:** pagina **"Previsione"** con il grafico di effettivo, previsione e settimana precedente;
  errore e skill mobili; versione del modello in uso e storia; pannello di monitoraggio con allarmi;
  confronto opzionale con i drift veri (§8.5). In modalità reale la pagina indica che il ML è disponibile solo con i dati demo.
- **Configurazione** (`.env.example`): `ML_ENABLED`, `ML_DECISION_HOUR=10`, `ML_TRAIN_WINDOW_DAYS=730`,
  `ML_RETRAIN_EVERY_DAYS=7`, `ML_EVAL_WEEKS=4`, `ML_BACKFILL_WEEKS=8`, `MLFLOW_TRACKING_URI`, soglie del
  monitoraggio.
- **Bootstrap della demo:** più lungo di qualche decina di secondi per training e backfill (§7.3).

## 13. Piano di consegna

Una milestone GitHub ("ML in produzione"), con branch e PR separati:

| Fase | Branch | Contenuto |
|---|---|---|
| A | `feature/ml-offline-backtest` | `features`, `quality`, `dataset`, `model`, `benchmark`, `backtest`, CLI e report. Nessuna infrastruttura: verifica il criterio di successo e tara soglie e iperparametri |
| B | `feature/demo-speed` | velocità 1 h/s (§11), indipendente dalle altre |
| C | `feature/ml-training-registry` | container MLflow, migrazione 0004, `ModelRegistry`, job di previsione, backfill nel bootstrap, `world_id`, API delle previsioni |
| D1 | `feature/ml-monitoring` | valutazione giornaliera, metriche mobili, KS, Page-Hinkley, allarmi, taratura delle soglie |
| D2 | `feature/ml-retraining` | retraining e promozione, rollback, verifica con la verità a terra |
| E | `feature/frontend-forecast-page` | pagina "Previsione" |
| F | `docs/ml-readme` | README (architettura ML, come leggere MLflow e il monitoraggio) |

## 14. Decisioni prese

| # | Domanda | Decisione |
|---|---|---|
| 1 | Output | previsione puntuale; P10–P90 in seguito |
| 2 | Metriche e successo | MAPE principale; skill ≥ 30% accettabile, ~40% obiettivo (rivisto dopo la fase A) |
| 3 | Benchmark | solo la settimana precedente; `forecast_load_mw` ignorata |
| 4 | Dati mancanti alla previsione | stima dalla settimana precedente, previsione degradata; ripiego sulla settimana precedente |
| 5 | Storico sporco | esclusione con regole generiche; incidenti veri solo per la verifica |
| 6 | Orologio | orologio dei dati (`sim_now` in demo) |
| 7 | Modalità | ML solo in demo |
| 8 | Data drift | KS sulla statistica D, su anomalie stagionali, finestre di 7 giorni; solo informativo |
| 9 | Concept drift | skill mobile a 28 giorni + Page-Hinkley; fa partire il retraining |
| 10 | Retraining | settimanale e su allarme; finestra mobile di 2 anni; promozione automatica con rollback |
| 11 | Storico delle previsioni | backfill onesto di 8 settimane |
| 12 | Modello | XGBoost unico, una riga per ora, target relativo al livello recente |
| 13 | Stack | MLflow, APScheduler, monitoraggio nostro; niente Evidently |
| 14 | Dove gira | nello stesso processo del backend, codice in `app/ml/` |
| 15 | Velocità demo | opzione 1 h/s per le presentazioni |

## 15. Esiti della fase A

Backtest walk-forward sulle ultime 48 settimane, riaddestramento settimanale su 2 anni, dati simulati con
incidenti (`scripts/forecast_report.py`, 3 seed):

| Seed | Modello (MAPE) | Settimana precedente | Skill | Errore sul picco | Mese peggiore |
|---|---|---|---|---|---|
| 42 | 3,66% | 5,97% | 39% | 3,7% | agosto (6,5%) |
| 7 | 3,33% | 5,26% | 37% | 3,6% | agosto (4,8%) |
| 123 | 3,61% | 6,01% | 40% | 3,8% | giugno (4,8%) |

Varianti del target (skill media sui 3 seed): relativo al livello a 7 giorni **39%**, relativo a D−1 38%,
in MW 36%. Gradi-ora di riscaldamento e raffrescamento e un modello più grande (1000 alberi, profondità 8)
non migliorano: restano fuori.

- **Criterio di successo:** la soglia accettabile (30%) è superata su tutti i seed. L'obiettivo del 45%
  non è raggiungibile in questo mondo simulato: anche la previsione `forecast_load_mw`, che conosce la
  formula vera del carico, sullo stesso periodo ha skill ~42% (3,16% contro 5,43%, seed 42). Il nostro
  modello copre circa il 90% della distanza tra benchmark e quel limite. **Decisione:** obiettivo
  rivisto al 40%.
- **Errori residui:** concentrati in agosto (chiusure di metà mese che si sommano a ondate di caldo, con
  solo due agosti nello storico di training) e nei giorni festivi.
- **Regole di qualità:** il confronto con le stesse ore delle settimane precedenti segnalava soprattutto
  estremi veri (pomeriggi estivi, giorni freddi, precisione < 10%) e avrebbe tolto al training proprio i
  casi difficili. La regola sui picchi isolati all'8% trova il 66–75% degli incidenti che spostano il
  totale nazionale di oltre il 10%, con precisione 82–90%. Gli incidenti piccoli (una zona minore) restano
  invisibili sul totale, ma pesano anche poco. Soglia al 6% scartata: instabile tra i seed.
- **Tempi:** un backtest di 48 settimane richiede 1–2 minuti; un addestramento pochi secondi, compatibile
  con il retraining della demo veloce.

## 16. Taratura del monitoraggio (fase D1)

Rigioco delle ultime 48 settimane con riaddestramento settimanale, controlli calcolati giorno per giorno e
confrontati con i drift veri del simulatore (`scripts/monitoring_report.py`, seed 42, 7 e 123: 1008 giorni
simulati). Un drift conta come rilevato se un allarme arriva entro 14 giorni dall'inizio; un allarme è
"falso" se non c'è un drift di carico in corso o iniziato da poco (i drift di offerta non toccano il carico
e valgono come falsi allarmi).

| Controllo | Soglia | Drift attesi rilevati | Ritardo mediano | Altri drift | Falsi allarmi |
|---|---|---|---|---|---|
| Page-Hinkley sul MAPE giornaliero | tolleranza 0,5 punti, soglia 9 | concept 7/12 | 3 giorni | 7 | 5 |
| Skill a 28 giorni | < 30% | concept 5/12 | 4 giorni | 5 | 4 |
| KS temperatura prevista | D > 0,70 | covariate 4/11 | 6 giorni | 4 | 4 |
| KS errore delle previsioni meteo | D > 0,50 | forecast 2/6 | 8 giorni | 1 | 1 |
| KS carico relativo di D−1 | D > 0,50 | concept 0/12 | – | 2 | 2 |

- **Page-Hinkley** è il controllo più utile: segnala metà dei concept drift in pochi giorni, con meno di
  due falsi allarmi l'anno. Tolleranze o soglie più basse rilevano 9 drift su 12 ma raddoppiano i falsi
  allarmi.
- **Skill a 28 giorni:** la soglia del 30% resta. Nei periodi normali la skill mobile si muove tra il 26% e
  il 37% (mediana per seed): la media annua del 37–40% è alzata dai periodi dopo un drift, in cui la
  settimana precedente sbaglia molto. Contare ogni giorno sotto soglia come un allarme darebbe 25 falsi
  allarmi: per questo un allarme scatta solo quando la condizione comincia.
- **KS:** il segnale è debole per natura. Nel simulatore la temperatura media di un giorno si discosta
  dalla norma stagionale di circa 3 °C: solo le ondate di caldo forti (+6–8 °C) si distinguono da una
  settimana calda qualunque. Il carico relativo di D−1 non vede i concept drift sul livello, che il
  livello a 7 giorni assorbe in una settimana. Coerente con la spec: gli allarmi KS sono informativi.
- **Prova sulla demo:** il concept drift del 30 gennaio (livello del carico −10%) è stato segnalato da
  Page-Hinkley il 31 gennaio, e dal KS sul carico relativo di D−1 alla prima previsione live controllata.

## 17. Esiti delle fasi C–E

Prova end-to-end con Docker sulla demo (seed 42, velocità fino a 1 ora simulata al secondo):

- **Primo addestramento e backfill:** circa un minuto. La v1 ha MAPE 4,60% sulle 8 settimane di backfill.
- **Riaddestramenti settimanali:** 23–24 s ciascuno, in un thread separato; le previsioni giornaliere sono
  continuate senza buchi. Entrambi i challenger sono stati promossi: v2 (MAPE 6,40% → 6,17% sui giorni
  confrontati) e v3 (6,33% → 6,07%).
- **Rollback:** la promozione manuale di una versione inesistente risponde 404; quella valida sposta
  l'alias `champion` e sospende le promozioni automatiche (verificato nei test di servizio).
- **Monitoraggio contro la verità a terra** (90 giorni): concept drift rilevati 2 su 2 (Page-Hinkley il
  giorno dopo il drift del 30 gennaio, skill a 28 giorni 10 giorni dopo quello del 12 dicembre), nessun
  falso allarme. I drift di temperatura e di previsione meteo risultano non rilevati perché iniziati
  durante il backfill, quando i controlli KS non girano.
- **Pagina "Previsione":** verificata con screenshot, con e senza confronto con i drift veri
  ([guida](../ml.md#4-reading-the-previsione-page)). I drift veri sono mostrati come linee di inizio: come
  fasce coprivano quasi tutto il grafico.
