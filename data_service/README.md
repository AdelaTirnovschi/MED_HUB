# MedHub · Pipeline ETL și API administrativ

## Faza 1 · Extracția locală

Modulul citește cele trei fișiere originale și întoarce în memorie un rezultat tipizat, cu poziții în sursă și diagnostice. CLI-ul afișează un sumar. Sintaxa `class Batch[T]` necesită Python 3.12 sau ulterior. Modulul a fost verificat cu Python 3.15.2 din `.venv` de la rădăcina Git. Dependențele directe sunt openpyxl pentru Excel și lxml pentru FEST. Fișierul `requirements.txt` fixează și versiunea et_xmlfile, cerută de openpyxl. Parserul EMA folosește modulul standard `csv`.

## Rulare în PowerShell

Din rădăcina repository-ului, pentru cele trei fișiere originale locale:

```powershell
cd data_service
..\.venv\Scripts\python.exe -m app.main --anmdmr "datasets/nomenclator(1).xlsx" --ema "datasets/sms-substances-list-20261213043538.csv" --fest "datasets/fest251(1).zip"
..\.venv\Scripts\python.exe -m compileall -q app
..\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Cu mediul activ și cele trei fișiere sub numele canonice din tabel, comanda este `python -m app.main` din `data_service`. Fiecare argument de fișier are prioritate. Căile furnizate explicit sunt absolute sau relative la directorul curent. Pentru fișierele nespecificate, modulul folosește exclusiv numele canonice în `data_service/datasets` sau în directorul dat prin `--datasets-dir`. Când lipsește un nume canonic, CLI-ul raportează fișierul lipsă. Alegerea unui export datat se face explicit prin argumentul sursei.

| Sursă | Nume canonic | Fișierul local verificat |
|---|---|---|
| ANMDMR | `nomenclator.xlsx` | `nomenclator(1).xlsx` |
| EMA SMS | `sms-substances-list.csv` | `sms-substances-list-20261213043538.csv` |
| FEST | `fest251.zip` | `fest251(1).zip` |

## Fluxul și contractele

```mermaid
flowchart LR
    X[Excel] --> A[extract_anmdmr]
    C[CSV] --> E[extract_ema]
    Z[ZIP cu XML] --> F[extract_fest]
    A -->|Batch de medicamente| R[ExtractionResult]
    E -->|Batch de denumiri| R
    F -->|Batch cu FestCatalog| R
    R --> S[summary]
    S --> T[Terminal]
```

`run_extraction(config)` transmite câte un `Path` fiecărui filtru în ordinea ANMDMR, EMA, FEST. Fiecare funcție poate fi apelată și separat. Obiectele returnate constituie legăturile dintre filtre și consumator. Orchestratorul grupează cele trei rezultate în `ExtractionResult`. De exemplu, `result.fest.records.interactions[0].groups` expune grupurile ordonate din prima regulă. `result.ema.diagnostics.rejections` păstrează poziția și motivul fiecărei respingeri.

- **ANMDMR.** Un obiect per rând Excel, cu CIM textual, denumire comercială, DCI integral, formă, concentrație, ATC, dată brută, ambalaj, referință APP și număr de rând. Se selectează o singură foaie compatibilă și se verifică antetele după nume. Coloanele proiectate în afara contractului sunt `Firma / tara producatoare APP`, `Firma / tara detinatoare APP`, `Actiune terapeutica`, `Prescriptie`, `Volum ambalaj`, `Valabilitate ambalaj`, `Bulina`, `Diez`, `Stea`, `Triunghi`, `Dreptunghi`. Ele descriu producția, prescrierea, caracteristici suplimentare de ambalaj și indicatori grafici. Variantele de ambalaj rămân trasabile prin rând, `Ambalaj` și `Nr / data ambalaj APP`.
- **EMA SMS.** Un obiect per denumire. Numărul logic începe cu 1 după antet, inclusiv când un câmp ocupă mai multe linii fizice. Se păstrează `#SMS_ID`, `Substance_Name`, `Is_Preferred_Name` ca boolean explicit, `Language`, `Substance_Domain`, `Status`. Pentru proveniență și relații declarate se preiau `Name_Source`, `Substance_Type`, `Created_Date`, `Last_Updated_Date`, `Parent_Substance`, `Replacement_Substance`. Formula, masa, InChIKey, comentariul, SVG și identificatorii auxiliari nu intră în contractul acestei faze. Numele de fișier identifică exportul. Datele de creare și actualizare aparțin înregistrărilor.
- **FEST.** Membrul exact `fest251.xml` trebuie să fie unic și să aibă cel mult 256 MiB decomprimați. Limita poate fi schimbată prin `extract_fest(path, max_xml_bytes=...)`. Parserul citește direct din arhivă și eliberează fiecare wrapper după procesare, inclusiv în secțiunile omise. DTD-urile sunt respinse. Rezolvarea entităților, accesul la rețea și recuperarea XML sunt dezactivate. Contractul cuprinde produse comerciale, produse generice, substanțe, concentrații, reguli și ATC-uri neevaluate. Pentru fiecare entitate se păstrează ID-ul wrapperului, momentul și statusul. ID-ul interior, când există, are câmp propriu. Rutele, ingredientele, referințele la produse și ambalaje, grupurile, membrii, sursele și regulile de afișare păstrează ordinea XML. Secțiunile de rambursare, prescriere și catalogul de ambalaje nu sunt necesare pentru acest contract. Referințele la ele pot rămâne nerezolvate.

Textele sunt păstrate inclusiv cu spațiile exterioare când conțin informație. În tabele un câmp gol sau compus exclusiv din spații este absent. Codurile, cantitățile și datele declarate rămân text. Celulele Excel selectate cu formulă, eroare sau tip neașteptat produc respingerea explicită a rândului. Astfel, un CIM numeric cu format de afișare specific nu primește o reconstrucție arbitrară.

| Cod CLI | Semnificație |
|---:|---|
| 0 | Extracție completă. Pot exista câmpuri opționale lipsă. |
| 1 | Una sau mai multe înregistrări au fost respinse. Sunt raportate unitățile citite, acceptate și respinse. |
| 2 | Eroare fatală de fișier, antet, structură, sintaxă sau argumente CLI. |

În FEST, repetarea unei secțiuni relevante direct sub rădăcină oprește extracția cu codul 2. Un câmp selectat aflat sub părintele așteptat, dar într-un namespace greșit, determină respingerea wrapperului cu poziție și motiv. Extensiile din afara câmpurilor selectate sunt ignorate.

Pentru tabele, diagnosticul numără câmpurile lipsă întâlnite până la prima eroare a fiecărui rând. Pentru FEST, lipsurile raportate acoperă ATC-ul produselor, compoziția nespecificată, numele englez și cele trei texte opționale ale regulilor. Alte elemente opționale, inclusiv numitorii și linkurile bibliografice, pot fi consultate direct în modele. CLI-ul arată cel mult cinci exemple de respingeri pe sursă. Un fișier fatal oprește orchestrarea. Registrele cu respingeri individuale produc un rezultat explicit incomplet.

## Rularea verificată pe fișierele din decembrie 2026

```text
MedHub | Phase 1 extraction
ANMDMR: nomenclator(1).xlsx / Worksheet (11.12.26)
  read=32992, accepted=32992, rejected=0
  Missing fields: Cod ATC=155, Concentratie=1047
EMA SMS: sms-substances-list-20261213043538.csv
  read=226933, accepted=226933, rejected=0
  Missing fields: Name_Source=107255, Parent_Substance=204713, Replacement_Substance=219692
FEST: fest251(1).zip / fest251.xml (2026-12-08T12:17:08)
  read=39116, accepted=39116, rejected=0
  Missing fields: Handtering=838, Interaksjonsmekanisme=177, LegemiddelMerkevare/Atc=264, NavnEngelsk=1, Situasjonskriterium=9832
ANMDMR: 32932 distinct CIM
EMA SMS: 73319 distinct SMS IDs, 73320 preferred names
  domain: {'Human use': 222108, 'Veterinary use': 4825}
  status: {'Current': 226933}
FEST: 9010 branded products, 2182 generic products
  branded ingredient references: {'RefVirkestoff': 766, 'RefVirkestoffMedStyrke': 11776}
FEST: 8672 substances, 7635 strengths
FEST: 11159 interactions, 22318 groups, 77732 members (76748 ATC, 984 direct)
  20734 references, 36712 display rules
  relevance: {'1': 4596, '2': 5960, '3': 603}
FEST: 458 not-evaluated entries
Extraction completed with missing-field warnings.
```

Față de reperele din noiembrie, ANMDMR are cu 54 mai multe rânduri și CIM-uri distincte. Există tot 60 de apariții suplimentare de CIM, tot 155 de rânduri fără ATC și cu 5 mai puține fără concentrație. EMA are cu 150 mai multe denumiri și cu 82 mai multe ID-uri. Cele 153.613 nume nepreferate și cele 73.320 preferate provin direct din CSV. Un ID are două nume preferate. Toate înregistrările au statusul `Current`.

FEST conține 118.260.199 octeți XML și cu 36 mai puține wrappere relevante. Diferențele pe categorii sunt −6 produse comerciale, −6 generice, +1 substanță, −24 concentrații și −1 ATC neevaluat. Numărul regulilor și al grupurilor coincide cu reperul. Cei 238 de membri suplimentari au ATC. 8.746 produse comerciale au ATC. Comparativ cu noiembrie există cu 32 mai puține referințe comerciale cu concentrație. Cele 766 fără concentrație, numerele surselor bibliografice, regulilor de afișare și distribuția relevanței coincid.

Verificarea independentă a recitit sursele și a comparat toate câmpurile selectate cu obiectele accesibile prin orchestrator, în ordinea sursei. Pentru XML s-a folosit și parserul separat `xml.etree.ElementTree`. Au fost verificate inclusiv CIM-ul repetat de la rândurile Excel 835 și 836, denumirea alternativă de la recordul CSV 2, un produs cu două rute și două referințe și o regulă cu grupuri de 1 și 16 membri. SHA-256 a fost folosit înainte și după extracție pentru verificarea integrității celor trei fișiere.

## Relațiile catalogului

Tabelul descrie relațiile principale ale catalogului. Fiecare cheie internă este separată de identificatorul original. Versiunea, sursa și poziția permit întoarcerea la înregistrarea care a justificat o asociere.

| Relație | Ce păstrează |
|---|---|
| Sursă 1–N versiuni de catalog 1–N înregistrări | Numele fișierului, data declarată, foaia sau membrul XML și poziția fiecărui rând, record sau wrapper. |
| Versiune ANMDMR 1–N medicamente și variante | Cheie stabilă per variantă, poziții sursă, CIM original, DCI, ambalaj și referință APP. Un CIM poate apărea pe mai multe rânduri. |
| Substanță standardizată 1–N identități de sursă 1–N denumiri | Identități EMA/FEST versionate, nume, limbă, flag preferat și proveniență. O asociere între surse va necesita o decizie trasabilă. |
| Produs N–M substanță, prin compoziție | Poziția declarată, tipul referinței, ID-ul FEST, concentrația și unitățile sursă. Legăturile la marcă și ambalaj păstrează tipul și ordinea. |
| Regulă FEST 1–2 grupuri ordonate 1–N membri | ID de regulă, relevanță, dovezi și texte originale. Fiecare membru păstrează fie codul ATC, fie referința directă și numele declarat. |
| Regulă 1–N referințe și 1–N reguli de afișare | Sursa bibliografică și linkul opțional, respectiv atributele codate și poziția. |
| Versiune FEST 1–N intrări neevaluate | Wrapper, dată, status și ATC. Colecție independentă de reguli. |
| Text sursă versionat 1–N traduceri revizuite | Limba țintă, versiunea traducerii, statutul revizuirii și legătura la original. |

Migrările viitoare aparțin EF Core. Python populează schema catalogului. Reutilizarea și distribuția datelor presupun verificarea licențelor, iar folosirea clinică presupune validare farmacologică.

## Faza 2 · Corelare deterministă

Surse pentru identitate și nomenclatură [EMA SPOR](https://spor.ema.europa.eu/) și [ANMDMR](https://nomenclator.anm.ro/medicamente).

`app/matching.py` aplică NFC, spații și litere mici. Indexul SMS păstrează toate denumirile și verifică unicitatea identității pentru Human use / Current. DCI folosește Latin, Romanian sau English. FEST folosește NavnEngelsk și verifică eventualele contradicții cu Navn. Referințele se rezolvă prin ID interior, cu verificarea tipului. Relațiile între substanțe rămân brute. Compoziția se compară integral după SMS, independent de ordinea surselor. Ordinea DCI se păstrează. Pentru combinații, câmpul de concentrație rămâne integral în sursă, iar comparația este `unknown`. Separatoarele `/` și `+` nu demonstrează asocierea valorilor cu ingredientul. Masa în mg se compară exact pentru g, mg și µg, cu operator L din 7445, fără numitor sau variante. Rândurile identice păstrează toate pozițiile. CIM cu formulări contradictorii intră în raportul de conflicte.

Corelarea folosește toate identitățile FEST confirmate prin EMA. Legăturile cu produsele FEST sunt dovezi suplimentare de compoziție și ATC. Stările confirmed, different și unknown descriu codul românesc. Formularea echivalentă rămâne necunoscută. Fără o cale declarată nu se deduce ruta. Comparația numerică separată folosește numai mase explicite, fără a stabili echivalență clinică.

Pe exportul din decembrie 2026, după excluderea conflictelor CIM, 24.564 rânduri au identitate EMA completă, 24.549 și identitate FEST completă. Din 6.512 combinații, 3.756 au fost acceptate. 21.193 rânduri au compoziție ordonată și ATC identice, 21.217 după eliminarea condiției de ordine. Aceste dovezi suplimentare cuprind 2.052, respectiv 2.076 combinații. Rândul 14344 are două identități confirmate, cu ordinea inversată în produsul FEST ID_033B017F-EA8F-4557-A4D2-FA935F58D573. Rândul 412 păstrează D10AF51, cu D10AD51 drept observație FEST distinctă.

## Faza 3 · Interacțiuni

`app/interactions.py` folosește [FEST v3.6](https://www.dmp.no/contentassets/3cb9b85e742745d4b1db7d899eb987b7/202511_implementeringsveiledning-fest-v3.6.pdf) §§8.1 și 11.3 și [ATC/DDD 2026](https://atcddd.fhi.no/atc/structure_and_principles/structure_and_principles). Un selector ATC 7180 valid acoperă descendenții la nivelurile 1, 3, 4, 5 și 7 caractere. Codurile fictive și nivelurile necunoscute rămân nerezolvate. Referințele directe folosesc ID-ul substanței. Selectorul ATC folosește exclusiv codul românesc confirmat și poziția produsului. Referința directă păstrează și poziția ingredientului, prin ID-ul exact FEST. Lookup primește doi indici de produs din aceeași versiune. Se cer produse distincte și identități diferite între grupuri. Contextul clinic rămâne unknown. Regula originală rămâne integrală, inclusiv criteriile situaționale și membrii fără acoperire. Codul 3 cu eticheta oficială Ingen tiltak nødvendig produce starea no_measures. Intrările neevaluate sunt separate. O căutare goală indică lipsa documentației în selecție și nu dovedește siguranța.

Ghidul [FEST v3.6 în engleză](https://www.dmp.no/contentassets/3cb9b85e742745d4b1db7d899eb987b7/202511_implementation-guide-fest-v3.6.pdf) §§8.1.1, 8.4, 8.5 și 11.3 confirmă domeniul selectorilor și separarea intrărilor neevaluate. Codurile speciale precum Z80AA01 sunt păstrate ca nesuportate.

Din 11.159 reguli, 3.032 potențial relevante, 7.541 nerelevante și 586 nerezolvate. 500 dintre cele selectate au criterii situaționale. Din 77.732 membri, 19.469 au potriviri, 57.464 nu au corespondent, 545 au referințe directe nerezolvate și 254 au coduri nesuportate. Cele 458 intrări neevaluate rămân independente. Cele 710 liste partajate acoperă 556.365 apariții. Măsurarea cu tracemalloc a indicat 17,15 s și un vârf de 17.390.538 octeți alocați de filtrul de interacțiuni.

Verificare XML independentă pentru ID_65AD5FF5-7260-443F-8AEC-9F8A012808F2 (V03AE02 și L04AD02, selectată), ID_66701204-07E4-414A-A413-AF8200DB220B (J05AX31 și L04AH01, exclusă) și ID_B9FF5E66-0F50-40EC-839F-AB9D00BE986A (referință directă ID_64DD97BF-2D1C-4AD9-86D9-C6D76E56A004).

## Faza 4 · Traducere

`app/translation.py` selectează cele patru câmpuri farmacologice. Google Cloud Translation Basic API v2 folosește `no` → `ro`, format `text`, model `nmt`. Clientul HTTPX trimite JSON prin POST la `https://translation.googleapis.com/language/translate/v2`. Cheia din `GOOGLE_TRANSLATION_API_KEY` se transmite exclusiv prin `x-goog-api-key`. Răspunsul `data.translations` trebuie să conțină câte un `translatedText` nevid pentru fiecare intrare, în ordinea cererii.

Loturile cuprind cel mult 128 de texte și 100.000 de octeți pentru întregul corp JSON UTF-8. Ținta este 5.000 de caractere per lot. Un text mai lung se trimite separat dacă încape în limite. Textele care depășesc limita de octeți sunt marcate `failed` cu `oversize`. Documentație Google pentru [limite](https://cloud.google.com/translate/quotas), [API v2](https://cloud.google.com/translate/docs/reference/rest/v2/translate) și [limbi](https://cloud.google.com/translate/docs/languages).

Cache SQLite local în `reports/translations-google-v2.sqlite`, cu cheie SHA-256 pe contractul `google:basic:v2:no:ro:text:nmt:v1` și originalul exact. Cache-ul anterior se păstrează separat. Revizuirea explicită prin save_review este rezervată unui proces autorizat extern. Modificarea originalului invalidează asocierea cu aprobarea precedentă. Semnalele structurale sunt indicative, cu revizuire necesară pentru valori numerice. Aceste verificări nu garantează traducerea semantică sau medicală.

Cererile externe necesită `MEDHUB_TRANSLATION_AUTHORIZED=yes` și o cheie configurată. În lipsa lor, textele fără cache rămân `absent`. Plafonul `MEDHUB_TRANSLATION_MAX_CHARS` este un întreg pozitiv de maximum nouă cifre, implicit 5.000 de caractere pe rulare. O valoare invalidă oprește etapa înainte de orice cerere. Plafonul se aplică și la `load` și importurile API. Fiecare încercare consumă lungimea textelor trimise, inclusiv la timeout. Sunt permise maximum trei încercări pentru timeout, 429 și erori tranzitorii selectate. Textele amânate rămân `absent` și apar în contorul `deferred`. Cache-ul reutilizat nu consumă plafonul.

Pentru un eșantion real, numai după autorizarea costurilor și a procesării, rulați din `MED_HUB\data_service` cu cheia deja configurată în mediu. Fiecare rulare are un plafon propriu.

```powershell
if (-not $env:GOOGLE_TRANSLATION_API_KEY) { throw 'Lipsește cheia Google din mediu' }
$env:MEDHUB_TRANSLATION_MAX_CHARS = '1000'
$env:MEDHUB_TRANSLATION_AUTHORIZED = 'yes'
try {
    ..\.venv\Scripts\python.exe -m app.main --stage translate
} finally {
    $env:MEDHUB_TRANSLATION_AUTHORIZED = 'no'
}
```

CLI afișează stările și contoarele `requests`, `characters`, `limit` și `deferred`. În exemplu, `characters` nu poate depăși 1.000. Dacă toate textele au deja traduceri în cache, numărul de cereri este zero. Testele automate folosesc transport HTTP simulat.

## Faza 5 · ETL și PostgreSQL

Din `MED_HUB\data_service` în PowerShell, cu Python ≥3.12 și mediul virtual existent la rădăcină.

```powershell
..\.venv\Scripts\python.exe -m pip install -r ..\requirements.txt
..\.venv\Scripts\python.exe -m app.main
..\.venv\Scripts\python.exe -m app.main --stage match
..\.venv\Scripts\python.exe -m app.main --stage interactions
..\.venv\Scripts\python.exe -m app.main --stage translate
psql "$env:MEDHUB_DATABASE_URL" -v ON_ERROR_STOP=1 -f sql/bootstrap.sql
..\.venv\Scripts\python.exe -m app.main --stage load
..\.venv\Scripts\python.exe -m compileall -q app tests
..\.venv\Scripts\python.exe -m unittest discover -s tests -v
..\.venv\Scripts\python.exe -m pip check
```

Setați MEDHUB_DATABASE_URL în mediu pentru baza de dezvoltare. Executați bootstrap o singură dată pe o bază nouă, goală, PostgreSQL 15 sau ulterior. Păstrați baza v1 separată, inclusiv istoricul. Contractul `medhub-v4` păstrează schema SQL și creează o versiune distinctă de `medhub-v3` pentru aceleași fișiere. Catalogul v3, textele și reviziile lui rămân intacte. Baza deja inițializată nu necesită bootstrap sau migrare. Pentru testul PostgreSQL folosiți o bază separată inițializată identic și MEDHUB_TEST_DATABASE_URL. Testul creează date sintetice. EF Core va reproduce DDL în producție. Python nu aplică migrări.

`app/main.py` păstrează extracția implicită. `app/pipeline/etl.py` coordonează filtrele, verifică SHA-256 înainte și după procesare și scrie raportul JSON local sub reports. Versiunea derivă din amprente și contractul de transformare. Reviziile traducerilor se leagă de rulare. `app/persistence.py` folosește [Psycopg 3](https://www.psycopg.org/psycopg3/docs/basic/transactions.html) și [blocare consultativă PostgreSQL](https://www.postgresql.org/docs/current/explicit-locking.html) pe sesiune. La următorul import, după obținerea blocării, execuțiile abandonate devin failed cu eroarea interrupted în DB și raport. Dacă se pierde conexiunea, raportul local indică database_state=unconfirmed. La reconectare, statusul din PostgreSQL este autoritativ. Un commit confirmat în DB rămâne intact. Tranzacția de încărcare începe după traducere.

`sql/bootstrap.sql` leagă catalog de source_version, product și interaction. Varianta stabilă folosește CIM și referința APP. Ambalajul rămâne în instantaneul produsului. Dacă APP lipsește, CIM trebuie să identifice neambiguu varianta. Coliziunile sunt raportate și excluse înainte de import. Composition leagă produsul de SMS și poziția numelui. Fest_substance leagă fiecare identitate FEST de SMS și dovada EMA. Matching păstrează legături suplimentare, cu strength opțional și chei compuse pentru coerența substanței. Atc_hit stochează o singură relație selector–produs. View-ul member_hit completează relațiile directe prin fest_substance și composition. Original_text, rule_text, translation și run_translation păstrează versiunile textelor. JSONB servește metadatelor sursă și rapoartelor.

```mermaid
flowchart LR
    Product --> Composition --> SMS
    FestSubstance --> SMS
    Product --> Matching --> FestProduct
    Matching --> FestSubstance
    Matching -. optional .-> Strength
    Rule --> Group --> Member
    Member --> ATC --> Product
    Member --> FestSubstance
    Rule --> Original --> Translation
```

Importul creează sau reutilizează exclusiv versiuni candidate. Publicarea viitoare necesită verificarea integrității, aprobarea de specialitate a catalogului și a traducerilor exacte, apoi schimbarea atomică a versiunii active printr-un proces autorizat separat. Nicio promovare automată. Testul PostgreSQL a fost omis pentru că instanța de test lipsește. Tranzacțiile și concurența reale rămân de verificat.

## Faza 6 · API administrativ

`app/api.py` folosește [FastAPI BackgroundTasks](https://fastapi.tiangolo.com/tutorial/background-tasks/) cu un worker și același orchestrator ca CLI. Configurați în mediu MEDHUB_API_TOKEN și MEDHUB_DATABASE_URL. Folosiți HTTPS sau rețea privată în deployment. Din data_service porniți local serviciul.

```powershell
..\.venv\Scripts\python.exe -m uvicorn app.api:app --host 127.0.0.1 --port 8000 --workers 1
```

În alt terminal, cu același token în mediu.

```powershell
$base = 'http://127.0.0.1:8000'
$headers = @{ Authorization = "Bearer $env:MEDHUB_API_TOKEN" }
Invoke-RestMethod "$base/health"
Invoke-RestMethod "$base/ready"
$job = Invoke-RestMethod "$base/api/v1/imports" -Method Post -Headers $headers
$url = "$base/api/v1/imports/$($job.run_id)"
do {
    Start-Sleep -Seconds 2
    $state = Invoke-RestMethod $url -Headers $headers
} while ($state.status -eq 'running')
$state
Invoke-RestMethod "$url/report" -Headers $headers
Invoke-RestMethod "$base/api/v1/catalog/version" -Headers $headers
```

Health verifică procesul. Ready verifică tokenul, sursele canonice și accesul la tabelele de control. Contractul OpenAPI se află la /openapi.json, cu interfață /docs. Clientul ASP.NET Core trimite POST fără corp sau parametri, reține UUID-ul și interoghează statusul până la succeeded sau failed. Raportul HTTP conține numai metrici selectate. Starea unpublished indică lipsa unei versiuni publicate. Exemple sintetice cu token fictiv.

```http
POST /api/v1/imports HTTP/1.1
Authorization: Bearer token-fictiv

HTTP/1.1 202 Accepted
{"run_id":"00000000-0000-4000-8000-000000000001"}

GET /api/v1/imports/00000000-0000-4000-8000-000000000001/report HTTP/1.1
Authorization: Bearer token-fictiv

HTTP/1.1 200 OK
{"status":"succeeded","result":"candidate_created","matching":{"products":2}}

GET /api/v1/catalog/version HTTP/1.1
Authorization: Bearer token-fictiv

HTTP/1.1 200 OK
{"status":"unpublished","version":null,"created_at":null}
```

Erori 400 pentru corp sau query la import, 401 pentru autentificare, 404 pentru execuție necunoscută, 409 pentru import concurent, 422 pentru UUID invalid, 503 pentru dependențe și 500 pentru erori neașteptate. Execuția în fundal nu supraviețuiește întreruperii procesului. Reconcilierea are loc la următorul import. Jurnalul medhub conține identificatori, etape, durate și contoare. Pentru nivel INFO configurați logging în procesul de lansare.

Verificare locală cu TestClient și serviciu simulat, 60 de teste trecute, inclusiv integrarea PostgreSQL 17 într-o instanță temporară. Testul `test_postgres_member_hit` compară relațiile Python cu view-ul SQL într-o tranzacție anulată la final. Rularea CLI până la translate a produs 24.549 rânduri acceptate, 8.443 respinse, 3.032 reguli și 5.699 texte distincte cu 1.122.512 caractere. Toate traducerile sunt absente, fără cereri externe. Prototip academic, fără validare clinică.

## Audit înainte și după

În `medhub-v3`, cele 3.756 de combinații păstrează concentrația brută. Numărul produselor cu concentrație necunoscută a crescut de la 4.794 la 8.059. Dintre legăturile cu produse FEST, 97.483 au comparație `unknown`, 75.744 `equal` și 184.616 `different`. Identitățile și regulile selectate coincid cu v2. Erorile neașteptate din ETL se înregistrează prin ID de rulare, etapă și cod, fără textul excepției sau traceback.

Datele din decembrie 2026 au rămas identice la verificarea SHA-256. Versiunea medhub-v1 selecta 17 produse, 4 SMS, 77 legături de produs, 4 reguli și 13 texte. Medhub-v2 identifică 24.549 variante, 869 SMS, 872 obiecte FEST, 28.848 legături de identitate și 357.843 legături suplimentare de produs. Cele 383.194 legături pe poziții de ingredient includ 132 fără concentrație FEST. Sunt 39.712 relații ATC–produs distincte. Fără echivalență de formulare demonstrată, toate produsele păstrează starea necunoscută pentru formulare.

Din 32.992 rânduri distincte, 7.449 au nume necunoscute, 874 au compoziție neconfirmată și 120 au conflicte CIM. Dintre cele 24.564 identități EMA complete, 14 nu au corespondent FEST și una are corespondent parțial. ATC este confirmat pentru 21.217 produse, diferit pentru 393 și necunoscut pentru 2.939. Raportul păstrează separat comparațiile de doză. Testele istorice care impuneau echivalența au fost înlocuite cu verificări explicite de identitate, context și asociere demonstrabilă a dozelor.

Exemple verificate în Excel, CSV și XML. Rândul 31, ABATIXENT, folosește înregistrările 80031 și 80021 pentru SMS 100000091294 și FEST ID_A6D5CEF8-C3A9-47AB-8A27-3F15638066FA. Rândul 14344 folosește SMS 100000092610 și 100000091629, înregistrările 94791 și 83636. Obiectele FEST ID_4F821786-24A5-420D-8C03-BA97CC67E222 și ID_4A5A0004-7069-4408-9248-0621DD4FB602 apar în ordine inversă în produsul norvegian. Rândul 29 are nume nerezolvat, 524 are DCI generic COMBINATII, 835–836 au coduri contradictorii. Rândul 4153 păstrează identitatea cu ATC absent.

Raportul local pentru rularea 8157f30f-67ce-4c71-999b-fe495d8044e5 a ocupat 353.503 octeți și a necesitat 73,326 s până la traducere, fără cereri externe. Durata depinde de mediu. Testele cu mock verifică contractele de lot, erori și reîncercări, revizii, SQL parametrizat, rollback și recuperare. Testele de integrare PostgreSQL verifică și coexistența contractelor v3 și v4. Verificarea automată Google folosește răspunsuri simulate.
