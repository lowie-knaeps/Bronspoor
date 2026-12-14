# Bronspoor

**Local-first AI research workspace for journalists.**
Audio -> timestamped transcript -> marked claims -> external sources ->
human editorial judgement. No accounts, no paid APIs, no cloud
transcription: audio and transcripts stay on your own machine.

## Why it exists

Journalists need to check claims from interviews without sending
sensitive audio to a cloud service, and without an AI inventing sources.
Bronspoor keeps the human in charge: the model only suggests claims,
every source keeps its provenance, and there is deliberately no
"truth score".

## Highlights

- Local transcription with faster-whisper, timestamped segments
- Claim suggestions via a local Ollama/Qwen model with
  Pydantic-validated structured output, plus a deterministic
  no-AI fallback mode
- Source search via Crossref and Wikipedia with full provenance
- FastAPI + React/TypeScript, SQLite, GitHub Actions CI
- Tested transcription/analysis queues with explicit failure states

> The detailed documentation below is in Dutch.

---

## Projectoverzicht

Een lokale journalistieke werkruimte: **audio → transcript met tijdstempels → gemarkeerde claims → externe bronnen → eigen beoordeling**.

Gebouwd als een afgebakend prototype voor een technische sollicitatieproef. Geen account, betaalde API, cloudtranscriptie of verplichte AI-server. Er worden geen voorbeeldbronnen of vooraf gegenereerde AI-antwoorden in de applicatie geladen.

## Functionaliteiten

- Neem audio op in de browser of upload een audiobestand. Whisper maakt lokaal een transcript met tijdstempels.
- Markeer passages, corrigeer het transcript en voeg handmatige claims of suggesties toe. Ollama kan optioneel AI-suggesties leveren.
- Zoek bij een claim naar externe bronnen via Crossref en Wikipedia. Bewaar de bronherkomst, beoordeel de resultaten en exporteer het dossier als JSON.

## Vereisten

- **Python 3.10–3.13**, **Node.js 22.12+ of 24+** en npm.
- Ongeveer 1 GB vrije ruimte voor dependencies en het standaardmodel.
- Windows PowerShell voor de onderstaande commando’s. De lokale validatie gebeurde op Windows met Python 3.10.6 en Node 24.16.0.

Op Linux/macOS gebruik je `.venv/bin/python` in plaats van `.venv/Scripts/python`. Die platformen zijn hier niet getest.

## Installatie op Windows

Behoud LF-regeleinden zodat Prettier dezelfde bestanden controleert als CI.
Gebruik voor een nieuwe checkout bijvoorbeeld `git clone -c core.autocrlf=false <repo-url>`.

Open PowerShell in de hoofdmap van de repository:

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r backend/requirements-lock.txt
cd frontend
npm ci
cd ..
```

`requirements-lock.txt` legt de daadwerkelijk geteste Python-omgeving vast, inclusief testtools. `requirements.txt` en `requirements-dev.txt` bevatten de directe dependencies en toegestane versies voor bewuste updates. `package-lock.json` legt de frontendomgeving vast. Na een dependency-update opnieuw testen en de lockbestanden bijwerken.

## Backend starten

Voer vanuit de hoofdmap uit in de eerste terminal:

```powershell
.venv/Scripts/python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

De [interactieve API-documentatie](http://127.0.0.1:8000/docs) bevat de gevalideerde request- en responseschema’s.

## Frontend starten

Open een tweede terminal in de hoofdmap:

```powershell
cd frontend
npm run dev
```

Open [de werkruimte](http://127.0.0.1:5173).

## Whisper configureren

Het standaardmodel is **faster-whisper `base`, CPU, int8**: bruikbaar op een gewone laptop, met een bescheiden download. De eerste transcriptie downloadt het model via Hugging Face (circa 145 MB); daardoor duurt die langer. Daarna worden modelbestanden uit de lokale cache gebruikt. Audio wordt niet naar Hugging Face gestuurd. PyAV levert de decoder; een aparte FFmpeg-installatie is voor transcriptie niet nodig.

Whisper detecteert standaard de audiotaal automatisch (`language=None`). Met `task="transcribe"` schrijft Whisper de opname uit in de taal die voor de transcriptie wordt gebruikt. De interface toont die taal bij de audio en elk segment behoudt zijn begin- en eindtijd. Gebruik een meertalig model zoals `base` of `small`.

Voor een Nederlandstalige sessie waarin de automatische detectie misgaat, zet je in PowerShell `$env:WHISPER_LANGUAGE = 'nl'` vóór het starten van FastAPI. Whisper gebruikt dan expliciet Nederlands voor nieuwe opnames in die backend­sessie. Bestaande transcripties blijven behouden. Om terug te keren naar automatische detectie, voer je `Remove-Item Env:WHISPER_LANGUAGE` uit en herstart je de backend.

Optioneel vooraf downloaden en controleren:

```powershell
.venv/Scripts/python -c "from faster_whisper import WhisperModel; WhisperModel('base', device='cpu', compute_type='int8')"
```

Voor een nauwkeuriger, zwaarder model: zet `$env:WHISPER_MODEL = 'small'` vóór het starten van de backend. `WHISPER_MODEL` accepteert ook een lokaal modelpad. Een volledig offline installatie vereist vooraf geïnstalleerde dependencies en een lokaal beschikbaar model. Bronzoeken heeft uiteraard internet nodig; er worden geen externe fonts of analytics geladen.

## Ollama configureren

De standaardmodus gebruikt **deterministische herkenningsregels**, geen AI: getallen en enkele Nederlandse vergelijkingswoorden leveren maximaal twaalf suggesties op. De interface noemt deze expliciet *Herkenningsregel*. Meningen zonder zulke patronen worden niet geselecteerd. Dit is een beperkte maar bruikbare modus zonder LLM.

Voor AI: installeer en start [Ollama](https://ollama.com/), kies een lokaal instruction-model dat Nederlands en structured output ondersteunt en download het. Bijvoorbeeld:

```powershell
ollama pull qwen2.5:3b
# Start zo nodig in een andere terminal: ollama serve
$env:OLLAMA_MODEL = 'qwen2.5:3b'
.venv/Scripts/python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Dit model is een configuratievoorbeeld, geen hier uitgevoerde modelbenchmark. De modelkwaliteit hangt af van model, taal en hardware. `OLLAMA_URL` is standaard `http://127.0.0.1:11434`; wijzig die alleen bewust. Met een externe URL verlaat het transcript je computer. Verwijder `OLLAMA_MODEL` om terug te keren naar herkenningsregels.

De lokale integratietest gebruikte het al beschikbare `qwen3:4b-instruct` op Ollama 0.40.4. Als dat model lokaal is geïnstalleerd, kun je die naam rechtstreeks in `OLLAMA_MODEL` zetten. Controleer de daadwerkelijk geïnstalleerde modelnamen met `ollama list` of de lokale `/api/tags`-route.

Ollama ontvangt maximaal de eerste **16.000 tekens aan volledige passages**. Het antwoord bevat maximaal twaalf voorstellen, of een lege lijst als geen passage geschikt is. Per keuze vraagt de app een begin- en eindsegment, een zelfstandige bewering in de gesproken taal, een claimtype, een korte verificatie-instructie en gerichte zoekwoorden. Pydantic valideert de JSON. De server valideert het bereik en haalt het letterlijke citaat uit het transcript. De app toont het citaat als primaire tekst. De bewerkbare werkformulering staat in de secundaire details.

De server slaat voor de hand liggende meningen en opname-introducties, gewijzigde numerieke waarden en dubbele beweringen met identieke woordvolgorde over. Begin van een zin, woordkeuze en context blijven moeilijk te beoordelen. Twee anders geformuleerde parafrases kunnen nog dubbel verschijnen. Het model kan transcriptiefouten overnemen of een statement verkeerd interpreteren. De journalist kan alle voorgestelde teksten corrigeren en spreekt het uiteindelijke oordeel uit. Bij ongeldige JSON of een onbekend passagenummer slaat de app een mislukte analyse op en toont ze **Opnieuw proberen**.

## Gebruik

1. Upload audio of kies **Audio opnemen**. Microfoontoegang werkt op localhost of HTTPS en vereist browsertoestemming. Stoppen start de upload en transcriptie automatisch.
2. Wacht op het transcript. Een browserrefresh onderbreekt het werk op de server niet. Selecteer een eerdere opname via het keuzemenu.
3. Klik op een tijdstempel om audio vanaf dat punt te beluisteren. Corrigeer transcripttekst via **Bewerken**.
4. Zodra een nieuw transcript klaar is, start de suggestieanalyse automatisch met herkenningsregels of het geconfigureerde Ollama-model. Ondertussen kun je lezen, tekst over één of meer aaneengesloten passages selecteren en **Markeer claim** kiezen. Gebruik **Opnieuw proberen** bij een mislukte analyse. Bij bestaande opnames zonder analyse of voorstellen kun je **Analyse starten** kiezen.
5. Open een controlepunt in de Intelligence-lijst. Het letterlijke citaat, het controlevoorstel en maximaal twee bronlinks staan bij elkaar. Gebruik **Toon passage(s)** om naar het transcript te springen. Via **Details en bewerken** kun je de werkformulering, verificatiereden, zoekterm en notities bewerken. Gebruik **Zoek bronnen** of **Alle bronnen** voor het bronpaneel. Gebruik korte, gerichte zoektermen. Engelse termen werken vaak beter voor Crossref. De app stuurt zoektermen pas naar externe providers bij een zoekopdracht.
6. Lees de bronpagina's. Bewerk beschrijvingen en notities, verwijder irrelevante resultaten of voeg eigen bronlinks toe. Wijzig de **Onderzoeksstatus** rechtstreeks op de kaart. **Afgerond** en **Terzijde gelegd** beschrijven je onderzoek. De journalist beoordeelt de bewering en de relevantie van elke bron.
7. Exporteer het dossier als JSON, inclusief oorspronkelijke bronmetadata, of verwijder een opname met alle gekoppelde gegevens.

Tekstselectie wordt per passage verankerd met Unicode-codepuntposities en een origineel citaat. Bij een transcriptcorrectie bewaart de app bestaande citaten en waarschuwt ze wanneer een koppeling verouderd is. Verandert het transcript tijdens de analyse, dan bewaart de app de correctie en vraagt ze om de analyse opnieuw te starten. Tijdstempels blijven aan de oorspronkelijke audio gekoppeld.

Op mobiel wissel je tussen **Transcript** en **Intelligence**. Het actieve controlepunt blijft geselecteerd bij het wisselen van tab.

## Technologieën en architectuur

```text
React / TypeScript / Vite
  ├─ MediaRecorder → multipart upload
  ├─ Transcript → exacte selectie / correcties
  └─ Claims → redactie / expliciet bronzoeken
                    │ HTTP / JSON, /api
FastAPI             ▼
  main.py           HTTP-routes, validatie, use-casecoördinatie
  models.py         Pydantic request- en responsecontracten
  db.py             SQLite, transacties, foreign keys en initialisatie
  transcription.py  Transcriber-grens + lokale faster-whisper-adapter
  analysis.py       seriële analyse, voortgang en controle van de gebruikte passages
  suggestions.py    herkenningsregels / optionele Ollama-adapter
  search.py         Wikipedia- en Crossref-adapters
                    │
  data/bronspoor.sqlite3 + data/audio/<uuid>.<ext>
```

- **Eén FastAPI-proces, één transcriptieworker.** Een thread verwerkt transcripties buiten de requestafhandeling. Maximaal drie wachtende of lopende transcriptietaken, inclusief uploads. De aparte analysewachtrij verwerkt maximaal één suggestieanalyse tegelijk, ook bij verschillende opnames. De client volgt beide taken tijdens verwerking. Na een serverherstart vereist een onderbroken transcriptie een nieuwe upload en een onderbroken analyse een expliciete herpoging. Gebruik één Uvicorn-worker.
- **SQLite via de standaardbibliotheek.** Geparametriseerde SQL, korte transacties, WAL en foreign-key-cascades. Een toevoegende migratie bewaart analysevoortgang naast de bestaande opnames en claims. Eerdere opnames houden hun opgeslagen werk en worden door de migratie niet automatisch geanalyseerd. Een geslaagde analyse met nul voorstellen blijft afgerond.
- **Duidelijke grenzen, weinig lagen.** HTTP-coördinatie blijft in `main.py`, externe integraties hebben aparte modules. Alleen voor transcriptie is een klein protocol nodig om dure inference onafhankelijk te testen. Testdoubles worden via de appfactory ingebracht; productie gebruikt altijd de echte adapter.
- **Pydantic + strict TypeScript.** Invoer en primaire responses zijn gevalideerd; React gebruikt gedeelde frontendtypes zonder `any`. De TypeScript-contracten worden in dit prototype handmatig onderhouden naast OpenAPI. Requests krijgen begrijpelijke foutmeldingen; dubbele suggesties overschrijven redactionele wijzigingen niet.
- **Geen frontendframework of state-library naast React.** Gewone CSS, beperkte lokale componentstate en `fetch` volstaan. Twee runtime-dependencies: React en React DOM. De interface werkt op desktop als split-screen en op mobiel met de tabs Transcript en Intelligence, met toetsenbordbediening, labels en zichtbare focus.
- **Bewust geen waarheidsscore.** Een passende zoekterm of modelzin is geen bewijs. De journalist blijft verantwoordelijk voor context, bronrelevantie en uiteindelijke beoordeling.

### Bronnen zonder verzinsels

De backend zoekt parallel via de [MediaWiki REST-zoekroute](https://www.mediawiki.org/wiki/API:REST_API/Reference/en) en de [Crossref REST API](https://www.crossref.org/documentation/retrieve-metadata/rest-api/). Wikipedia gebruikt de gedetecteerde interviewtaal voor Nederlands, Duits en Engels, met Nederlands als standaard. De provider levert titels, artikelsleutels en tekstfragmenten. Crossref levert DOI's en, waar beschikbaar, auteurs, publicatienaam, jaar en abstract. De bronlink gaat via de DOI-resolver naar de publicatie. Beide diensten zijn zonder betaalde sleutel bruikbaar. Stel `SOURCE_CONTACT` in op een eigen project-URL of contactadres voor de [Wikimedia User-Agent](https://www.mediawiki.org/wiki/Wikimedia_APIs/Access_policy).

Elk zoekresultaat krijgt provider, zoekterm, tijdstip en een ongewijzigde oorspronkelijke metadata-snapshot. Titels, beschrijvingen, URL's en notities blijven bewerkbaar. Een aangepaste URL krijgt het label **Handmatig**; de originele metadata blijven beschikbaar via de JSON-export. Zelf toegevoegde links worden niet door de server bezocht en worden expliciet als niet gecontroleerd gemarkeerd. Er worden geen willekeurige URL's gescrapet of door een LLM verzonnen.

De app vraagt per provider maximaal twaalf kandidaten op. Wikipedia en Crossref gebruiken dezelfde relevantiebeoordeling met onderwerp, vaktermen en relaties. Titelmatches wegen zwaarder. Het bronpaneel onderscheidt ontvangen, relevante en gefilterde kandidaten, providerfouten en nieuw opgeslagen bronnen. Onder **Waarom gevonden?** staan de oorspronkelijke zoekterm en de relevante signalen.

Een titel- of abstractmatch zegt waarom een resultaat verscheen. De inhoudelijke bewijskracht beoordeelt de journalist na het lezen van de bron. Woordoverlap kan synoniemen en vertalingen missen. Bij uitval van één provider levert de andere zijn resultaten met een zichtbare waarschuwing.

## Beperkingen

- Audio, transcript, claims en wijzigingen staan standaard in `backend/data/`, buiten git. `DATA_DIR` kan vóór het starten worden gewijzigd. Browseropnames worden in geheugen opgebouwd tot stoppen; daarna worden ze lokaal geüpload.
- **100 MB en 30 minuten** per bestand. De uploadlimiet wordt bij het lezen gecontroleerd; de audiolengte na decoderen door Whisper/PyAV. Dit is geen harde RAM-limiet voor kwaadaardige of sterk gecomprimeerde bestanden. Onleesbare bestanden en audio zonder spraak krijgen een foutstatus.
- Bestandsnamen worden niet als opslagpad gebruikt. De server genereert UUID-paden. Handmatige links accepteren alleen HTTP(S), zonder credentials. React rendert externe tekst als tekst; providersnippets worden van markup ontdaan.
- Dit is een **lokale applicatie voor één journalist**: geen login, rollen, encryptie, multi-user-conflictoplossing of productiehardening. Bind de backend aan `127.0.0.1`. Publiceer dit prototype niet als publieke dienst zonder die zaken toe te voegen.
- Opgeslagen gegevens blijven bestaan totdat je ze verwijdert. Opname verwijderen wist ook transcript, claims en bronnen. JSON-exports en modelcaches worden daarmee niet verwijderd. Een cloudgesynchroniseerde werkmap (zoals OneDrive) kan lokale bestanden synchroniseren; gebruik voor vertrouwelijke interviews een geschikte niet-gesynchroniseerde `DATA_DIR`.
- De standaardconfiguratie verstuurt alleen expliciet ingevoerde zoektermen naar Wikipedia en Crossref. Lokale Ollama ontvangt transcriptpassages. De eerste modeldownload en package-installatie vragen internet.

## Implementatievolgorde binnen circa acht uur

| Stap | Richttijd | Afbakening |
| --- | ---: | --- |
| Repository en ontwerp | 0,5 u | Lege repository, gegevensmodel en servicegrenzen |
| Backend en opslag | 1,5 u | Uploads, worker, taakstatussen, transcript, CRUD |
| Claims en bronnen | 1,5 u | Selectieankers, suggesties, live providers, herkomst |
| Interface | 2 u | Opname, speler, split-screen, bewerking, foutstaten |
| Tests en documentatie | 2,5 u | Regressies, echte transcriptie, browserflow, README |

Dit is een scopeverdeling, geen claim over werkelijk bestede uren. Productie-infrastructuur, universele websearch, automatische verificatie en complexe diarization vallen buiten deze opdracht.

## Tests en kwaliteitscontroles

Vanuit de root:

```powershell
.venv/Scripts/python -m pytest backend/tests -q
.venv/Scripts/python -m ruff check backend scripts
.venv/Scripts/python -m ruff format --check backend scripts
.venv/Scripts/python -m pip check
```

Vanuit `frontend`:

```powershell
npm test
npm run build
npm run format:check
npm audit
```

De snelle tests downloaden geen modellen en gebruiken geen internet:

- Backend: upload → worker → transcript → suggestie → bewerking → bron → export → herstart → verwijderen; grensoverschrijdende passagekoppelingen; uploadfouten; herstel van onderbroken taken; bronherkomst; veilige linkinvoer; gedeeltelijke provideruitval; ongeldige Ollama-uitvoer en letterlijke citaatvalidatie.
- Frontend: upload en handmatig markeren via de API; zichtbare backendfouten; gedeeltelijke Unicode-tekstselectie; transcriptbewerking; geweigerde microfoontoegang; opname stoppen en vrijgeven van microfoontracks.

## GitHub Actions CI

De workflow [Checks](.github/workflows/checks.yml) is aangemaakt voor pushes naar `master` en pull requests met `master` als doelbranch. Een push naar een PR-bronbranch loopt via het pull-request-event. Een nieuwere run voor dezelfde ref en hetzelfde event annuleert de oudere run.

De Windows-job gebruikt Python 3.10 en Node.js 24. Hij installeert de vastgelegde dependencies en draait `pip check`, Pytest, Ruff-lint en de Ruff-formatcontrole. Voor de frontend draait hij `npm ci`, Vitest, de Prettier-formatcontrole en de productiebuild inclusief TypeScript-controle. `npm test` gebruikt `vitest run` en sluit automatisch af. De tests werken met tijdelijke gegevens en testdoubles voor externe services en browserfuncties. CI heeft toegang tot de pakketregisters nodig voor installatie. De job gebruikt alleen leestoegang tot de repository en vereist geen persoonlijke gegevens, extra secrets, microfoon, modelserver of live bronproviders.

De CI-commando’s worden ook lokaal uitgevoerd. Bekijk de status van een specifieke commit op [GitHub Actions](https://github.com/missingdjosse/Bronspoor/actions/workflows/checks.yml). Het lokale bewijs en de afzonderlijke optionele live proeven staan in [VALIDATION.md](VALIDATION.md).

## Ontwikkelwerkwijze

Codex helpt bij onderzoek, implementatie en technische reviews. [AGENTS.md](AGENTS.md) bevat de vaste projectafspraken. De [bronspoor-review-skill](.agents/skills/bronspoor-review/SKILL.md) beoordeelt het wijzigingspakket voordat Lowie het krijgt. Lowie beoordeelt voorgestelde aanpakken en diffs zelf. Geautomatiseerde tests en CI controleren reproduceerbaar gedrag. Live AI-, transcriptie- en providerproeven worden apart gerapporteerd in [VALIDATION.md](VALIDATION.md).

## Optionele live tests

Maak op Windows synthetische Nederlandse en Engelse testopnamen. Gebruik een PowerShell-runtime die de geïnstalleerde Nederlandse Windows-spraakstem kan zien. Hier werkte PowerShell 7 met Microsoft Bart.

```powershell
pwsh -NoProfile -File scripts/create-test-audio.ps1
```

Met beide servers actief en het standaardmodel beschikbaar:

```powershell
# Vanuit de root: echte Whisper-transcriptie en live bronzoeker via HTTP
.venv/Scripts/python scripts/smoke.py
# Met Ollama ingeschakeld in de backend
.venv/Scripts/python scripts/smoke.py --provider ollama

# Vanuit frontend: echte browser, echte API, echte Whisper, echte bronnen
npx playwright install chromium
npm run test:e2e
```

De API-test controleert een Nederlands transcript, letterlijke claimankers, beide bronproviders en opgeslagen claims. Na succes schrijft hij `artifacts/smoke-evidence-<provider>.json` en verwijdert hij zijn opname. De Chromium-onderzoekstest controleert transcriptcorrectie, selectie, bronnen, claim- en bronbewerking, opslag na refresh en mobiele breedte. Start de backend met `OLLAMA_MODEL` om daarbij ook een echte AI-claim en de bijbehorende originele passage te controleren. De tweede Chromium-test gebruikt de Engelse fixture als synthetische microfooninput voor de native MediaRecorder. De live tests zijn afhankelijk van netwerk, providerbeschikbaarheid en de synthetische stem.

## Wat is daadwerkelijk geverifieerd?

Zie [VALIDATION.md](VALIDATION.md) voor de uitgevoerde controles en waargenomen resultaten. Het verslag vermeldt welke tests testdoubles gebruikten en welke echte transcriptie, modelinference of externe requests uitvoerden.

De browsertests gebruiken synthetische Nederlandse en Engelse audio. De aanvullende transcriptiecontrole gebruikt een door een mens ingelezen Nederlands fragment. Duitse audio, opnamen met interviewruis of meerdere sprekers en een fysieke microfoon zijn buiten deze testronde gehouden.

## Mogelijke volgende stap

Voor uitbreiding eerst: transcriptiekwaliteit meten op echte Nederlandstalige interviews (ruis, accenten, meerdere sprekers), een passend lokaal Ollama-model evalueren, bredere zoekproviders onderzoeken en pas daarna authenticatie, migraties en een duurzame taakqueue toevoegen als de gebruikscontext dat vraagt.

Integratiedocumentatie: [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs), [FastAPI](https://fastapi.tiangolo.com/).
