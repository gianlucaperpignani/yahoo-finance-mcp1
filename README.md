# yahoo-finance-mcp1
# Sprint 2 — release 1.7.64

Policy quantitative e parametri discovery sono distinti in `risk_policy.json`
e `screening_config.json`. `release_contract.json` ne fissa gli SHA e il pin
del pacchetto rischio esterno 1.3.7; il motore non viene duplicato qui.
I valori finanziari r6 restano invariati. Il Mandato originale resta autorità.

`/status` e `get_server_status` espongono `runtime_manifest`: hash effettivi
di codice/mappe, commit Render, policy e versioni delle dipendenze installate.
Il manifest di runtime non prova il completamento di un ciclo né la consegna.
L'archivio per ciclo e il recupero scritture appartengono alle skill aggiornate:
pipeline1.6.0, audit_bundle1.0.0, registry_outbox1.0.0. Gli artefatti privati
restano nel Registro originale con backup tecnico compresso su Drive;
non caricare conto, bundle o credenziali nella repo pubblica.

Verifica locale: `WARMER=0 python -m unittest discover -s tests -v`.
La CI esegue gli stessi test su push e pull request. Le due fixture storiche
live non presenti sono esplicitamente saltate; i test restanti sono offline.
Render continua a usare la sua modalità attuale di deploy: la CI da sola non
impedisce un auto-deploy già avviato. Pubblicare su main solo dopo test e review.

`scan_cycle_candidates` coordina Level A e Fusion in background e applica un
budget globale di dieci nuovi candidati prima della chat. I fallimenti delle
singole sorgenti restano espliciti; COMPLETE non autorizza ticket.

`adaptive_config.json` fissa il protocollo mensile: 30 coorti di training,
10 di validazione e 10 shadow realmente successive al congelamento. Le coorti
sono complete, non sovrapposte e senza dati futuri. `adaptive_method.py`
confronta profili di ranking, benchmark e drawdown senza cambiare soglie di
rischio. Uno stato proposto diventa efficace solo dopo persistenza e rilettura.
`outcome_ledger.py` separa copie, operazioni attribuite e risultati sconosciuti;
commissioni con convenzione non attestata restano non valutabili.
`event_evidence.py` richiede fatti verificati e provenienza delle fonti, non il
solo nome dell'editore. Il Mandato corrente r8 autorizza l'evoluzione del metodo,
mentre ogni operazione reale continua a richiedere conferma dell'utente.


Release1.7.50 integra il download compresso delle opportunità, il collettore
shadow con richieste di acquisizione riprendibili, scope DISCOVERY per il ranking,
attribuzione ticket/esecuzioni/uscite e KPI per categoria. La calibrazione resta
separata dalla probabilità originale; costi o identificativi ignoti non vengono
inventati. registry_formula_contract.json registra gli hash delle269 formule
osservate; formula_contract.py controlla anche21 soglie del testo master.
Il test pianificato reale resta distinto dalla validazione del software.

Release1.7.50 separa data di acquisizione e seduta di valorizzazione delle coorti.
learning_sessions.py vincola il piano a calendari/chiusure effettivi; un prezzo
successivo non chiude la vecchia seduta. mandate_targets.py legge soltanto gli
obiettivi iniziali dal master autenticato. learning_costs.py normalizza preview
read-only senza inventare costi di uscita. Il campione reale resta da maturare.

Release1.7.56 collega il collettore read-only al cron `/warm` esistente.
Non attivare prima di pubblicare ArchiveGateway1.2.0. Istruzioni e limiti
sono in `apps_script/SETUP.md`, sezione Collettore autonomo.

Release1.7.60: normalizzazione UTC del solo campo `rate.date` di eToro v2,
secondo schema ufficiale; risposta grezza e prova della conversione conservate.
I timestamp generici restano rigorosi e quote vecchie/future non diventano valide.
Recupero una tantum delle ENTRY bloccate solo con risposte archiviate che
dimostrano timestamp rate senza suffisso; checkpoint prima di riprendere.
Codici di validazione sicuri e stato DEGRADED se esistono attività bloccate.

Release1.7.59: recupero una tantum delle attività bloccate dai soli errori
transitori di archivio. Mantiene identità, argomenti e riferimenti originali,
registra errore e tentativi precedenti e verifica il checkpoint prima di
eseguire. Non riapre ciclicamente tentativi esauriti o errori di autenticazione.

Release1.7.58: richieste gateway serializzate nel processo, retry limitati
del probe transitorio e restore cache a quattro bucket per tick. Status compatto
con riferimenti al manifest completo e misure di chiamate/byte; nessuna cache
degli esiti di rischio. Script Google1.2.0 invariato. Test sintetici a790 serie
non certificano carico reale prolungato, slot feriale o apprendimento.

Release1.7.61: recover superseded collection tasks without claiming their execution;
reopen once the exact-session EXIT requiring the new verified adjustment bridge.
Yahoo histories retain provider raw closes and adjusted/raw factors. Shadow exit
comparison uses adjusted exit close divided by the entry-session factor, with
source/hash evidence. Reported splits require a separate verified share-unit
bridge and remain blocked; raw/adjusted factors alone cannot establish their
basis. Missing factors remain blocked. This is a
provider total-return comparison, not real P/L or a live executable quote.
Scanner archives retry independently on existing /warm ticks; transient signed
archive operations receive one idempotent retry. No risk thresholds, cohort
horizons, credentials, order permissions or schedules change.

Release1.7.62 hardens partial adjustment evidence, action dates, local entry
sessions and explicit minor-currency units. Existing invalid inputs remain blocked.
Price-cache restore continues automatically in verified blocks after restart,
without waiting for another scheduled warm call; failures retain backoff.

Release1.7.63 gives manifest commits a bounded90s timeout and reconciles lost
acknowledgements against the signed head/exact immutable object. Other requests
retain25s. Persist up to4 verified cache buckets per manifest to reduce repeated
full-manifest validation; expose physical attempt counts and failure action.

Release1.7.64 applies the existing BRK.B→BRK-B alias before calendar selection,
so the share-class suffix cannot become an unknown foreign exchange. Unknown
foreign suffixes remain unverified; no universe member or data gap is hidden.

### Verifiche dati eToro (dicembre 2026)

- I metadati di Moog Class A sono richiesti a eToro come `MOG.A` (ID 9620);
  la chiave storica Yahoo rimane `MOG-A` e la verifica d'identità resta obbligatoria.
- L'universo corrente USA esclude WBD, KVUE e TECH e sostituisce PSKY con SKYD.
  La copertura attesa passa da 580 a 577, senza modificare gli archivi storici.
  UTZ non era nel 580 e non viene più precaricato tra gli extra.
- L'archivio tecnico è parziale se `scan_complete=false`, anche quando il job
  termina o l'archivio è verificato. Il percorso `/cycle-archive/<job_id>`
  con `archive_object_id` consente di verificare la copertura originale senza
  rilanciare una scansione. Non attribuire un archivio a un altro slot.
- Per una verifica in sola lettura, nell'ambiente già autenticato:
  `python etoro_close_reference.py --session YYYY-MM-DD 4167 14356`.
  La data deve essere quella dell'ultima seduta ordinaria conclusa secondo il
  calendario. Il comando usa solo `closingPrices.daily`, restituisce i record
  richiesti e nessuna credenziale, e fallisce se le date non coincidono,
  mancano record o sono ambigui. Il riferimento di chiusura non è un bid/ask,
  non è collegato automaticamente al motore di rischio e non autorizza ordini.

### Recupero dati senza riavviare lo scanner

- `GET /broker-close-reference?session=YYYY-MM-DD&instrument_ids=<ID>,<ID>`
  (MCP: `get_broker_close_reference`) legge la fonte ufficiale eToro con
  l'autenticazione già configurata, proietta soltanto gli ID richiesti e conserva
  data e hash della risposta. Una lettura condivisa ogni 5 minuti per processo,
  con attesa esplicita sul 429. Nessun prezzo scaduto è usato dopo un errore.
  Il chiamante attesta con il calendario la seduta attesa e usa soltanto
  `MATCHED` come prova di **chiusura**, mai come bid/ask, quota corrente o prezzo
  contabile. Non inserire questa risposta nell'envelope `etoro_rates`; se la
  pipeline non accetta un riferimento di chiusura separato, tenere il blocco.
- `GET /scan-slot-evidence?slot=YYYY-MM-DD%7CHH:MM`
  (MCP: `get_scan_slot_evidence`) riapre il più recente archivio tecnico
  verificato soltanto se corrisponde esattamente allo slot richiesto e al suo
  intervallo di acquisizione. Il percorso dell'archivio compatto resta quello
  verificato. `PARTIAL` conserva la copertura, non diventa `COMPLETE` e
  non attesta rischio, scrittura sul Registro o autorizzazione di ticket.
- Il campo `diagnostics` degli archivi nuovi riporta, separati per fase,
  copertura delle antenne, candidati di fusione, veti non mutuamente esclusivi
  e scarti della selezione. Negli archivi precedenti il campo può essere nullo:
  non significa zero scarti. Il confronto tecnico per settore esteso o notizie
  non confermate usa soltanto candidati già rilevati sia dal radar volume sia
  da momentum, esclude il prezzo esteso e i dati tecnici segnalati come non
  correnti, e mostra al massimo tre esempi. Non modifica shortlist, controlli
  del Mandato o autorizzazioni e non ripete la scansione.
- In caso di errore dello scanner separare riesame del portafoglio, candidati
  conclusi e candidati sospesi. Un dato essenziale mancante resta bloccante per
  la decisione che ne dipende, senza retrodatare le fonti o le ricevute.

L'universo USA corrente scende a 576 dalla nuova versione: AES ha cessato
le negoziazioni il 2 dicembre 2026. Non si riscrivono i denominatori storici.
