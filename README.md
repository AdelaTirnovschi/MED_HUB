
# MedHub – Sistem de integrare și prelucrare a datelor farmacologice

## Descrierea proiectului

Proiectul constă în dezvoltarea unui modul în Python pentru integrarea datelor farmacologice provenite din trei surse oficiale, în vederea construirii unei baze de date unitare cu medicamente, substanțe active și interacțiuni medicamentoase.

Sistemul va implementa un pipeline ETL (Extract, Transform, Load) pentru extragerea, normalizarea, corelarea deterministă, traducerea, validarea și persistarea datelor.

Modulul va expune un REST API care va permite comunicarea cu aplicația medicală MedHub, dezvoltată în ASP.NET Core, utilizând Vertical Slice Architecture.

## Faza 1: Proiectarea arhitecturii și extragerea datelor

În această fază se va defini arhitectura modulului Python și se vor implementa mecanismele de extragere a informațiilor din trei surse farmacologice oficiale:

- **ANMDMR (Excel)** – nomenclatorul medicamentelor autorizate în România, conținând denumiri comerciale, substanțe active, coduri ATC, concentrații și forme farmaceutice.
- **EMA Substance Management Service (CSV)** – registrul european al substanțelor, conținând identificatori standardizați și denumiri în mai multe limbi.
- **FEST (XML/ZIP)** – baza de date a Agenției Norvegiene a Medicamentului, conținând substanțe active, produse medicamentoase, peste 11.000 de reguli de interacțiune și descrieri farmacologice.

În cadrul acestei faze, sistemul va realiza:

- Organizarea proiectului într-o arhitectură modulară, cu responsabilități clar separate.
- Definirea modelelor interne de date și proiectarea schemei relaționale PostgreSQL.
- Configurarea surselor de date, a conexiunilor și a credențialelor serviciilor externe prin variabile de mediu.
- Implementarea unui parser dedicat fiecărei surse.
- Extragerea informațiilor relevante și transformarea acestora în structuri de date interne.
- Păstrarea identificatorilor originali și a informațiilor privind proveniența și versiunea datelor.
- Identificarea fișierelor invalide, a înregistrărilor incomplete și a erorilor de parsare.

**Rezultat funcțional:** O aplicație Python modulară și configurabilă, capabilă să proceseze independent cele trei surse și să furnizeze date structurate pentru etapele ulterioare ale pipeline-ului.

## Faza 2: Normalizarea și corelarea deterministă a datelor

Implementarea unui algoritm determinist pentru stabilirea corespondențelor dintre medicamentele autorizate în România și substanțele farmacologice din sursele internaționale.

- Normalizarea reprezentării textuale a datelor, fără modificarea semnificației farmacologice.
- Construirea unor structuri eficiente de căutare pe baza identificatorilor EMA și a denumirilor oficiale ale substanțelor.
- Corelarea substanțelor din ANMDMR și FEST prin intermediul registrului EMA.
- Verificarea identității complete a compoziției și raportarea separată a dovezilor privind ATC, forma și calea de administrare. Echivalența cu un produs FEST este o dovadă suplimentară opțională.
- Identificarea și excluderea corespondențelor ambigue, contradictorii sau insuficient documentate.
- Eliminarea înregistrărilor duplicate, fără pierderea informațiilor despre produsele și formulările distincte.
- Generarea unui raport statistic privind corespondențele identificate, înregistrările respinse și motivele excluderii acestora.

Algoritmul nu va utiliza tehnici de fuzzy matching, asocieri probabilistice sau aproximări ale identității substanțelor. Medicamentele pentru care corespondența nu poate fi confirmată vor fi excluse din catalogul aprobat.

**Rezultat funcțional:** Un catalog medicamentos integrat, construit prin asocieri deterministe și trasabile între cele trei surse, însoțit de un raport privind calitatea și acoperirea datelor.

## Faza 3: Prelucrarea regulilor de interacțiune medicamentoasă

Procesarea bazei de cunoștințe FEST și asocierea regulilor de interacțiune cu substanțele și medicamentele identificate în etapa precedentă.

- Extragerea regulilor de interacțiune și a grupurilor de substanțe asociate acestora.
- Rezolvarea referințelor directe către substanțe și interpretarea codurilor ATC ierarhice la nivelul produsului românesc, conform specificațiilor FEST. Aplicabilitatea clinică rămâne dependentă de context.
- Identificarea regulilor relevante pentru catalogul medicamentos integrat.
- Păstrarea structurii originale a grupurilor de substanțe.
- Extragerea clasificărilor interacțiunilor, mecanismelor farmacologice, consecințelor clinice, recomandărilor de gestionare, criteriilor situaționale și referințelor bibliografice.
- Verificarea integrității referințelor dintre substanțe și regulile de interacțiune.
- Diferențierea situațiilor neevaluate de interacțiunile pentru care sursa precizează că nu sunt necesare măsuri.

Sistemul va păstra informațiile furnizate de sursa originală, fără a genera recomandări medicale suplimentare. Absența unei reguli de interacțiune nu va fi interpretată drept confirmarea siguranței unei combinații medicamentoase.

**Rezultat funcțional:** O bază de cunoștințe structurată, care conține regulile de interacțiune relevante pentru catalogul medicamentos și relațiile necesare utilizării acestora de către aplicația ASP.NET Core.

## Faza 4: Traducerea automată și validarea datelor

Integrarea serviciului Google Cloud Translation Basic API v2 pentru traducerea descrierilor farmacologice din limba norvegiană în limba română.

- Identificarea descrierilor textuale distincte asociate regulilor de interacțiune selectate.
- Implementarea traducerii în loturi prin intermediul Google Cloud Translation Basic API v2.
- Implementarea unui mecanism de caching pentru reutilizarea traducerilor existente și evitarea cererilor redundante.
- Păstrarea atât a textelor originale, cât și a traducerilor.
- Verificarea structurală a traducerilor, inclusiv a valorilor numerice, unităților de măsură și câmpurilor lipsă.
- Gestionarea erorilor de comunicare, a limitelor de utilizare și a reîncercării cererilor eșuate.
- Gestionarea statutului de verificare și aprobare a traducerilor.
- Invalidarea aprobărilor anterioare atunci când textul original este modificat.

Traducerile generate automat vor fi diferențiate explicit de cele verificate și aprobate din punct de vedere medical. Validarea structurală automată nu înlocuiește verificarea medicală și lingvistică de specialitate.

**Rezultat funcțional:** Un set de descrieri farmacologice disponibile în limba română, însoțite de textele originale, statutul verificării și informațiile necesare reutilizării traducerilor.

## Faza 5: Persistența și actualizarea bazei de date

Implementarea componentei responsabile de stocarea și actualizarea catalogului farmacologic integrat în PostgreSQL, precum și coordonarea etapelor pipeline-ului ETL.

- Stocarea variantelor ANMDMR, identităților EMA și FEST, legăturilor opționale de produs, selectorilor, regulilor, traducerilor și referințelor bibliografice în schema versionată.
- Respectarea constrângerilor de unicitate și integritate referențială.
- Implementarea importurilor tranzacționale pentru prevenirea stărilor inconsistente ale bazei de date.
- Asigurarea posibilității executării repetate a pipeline-ului fără introducerea înregistrărilor duplicate.
- Gestionarea versiunilor surselor de date și identificarea înregistrărilor afectate de actualizări.
- Păstrarea identificatorilor stabili și a referințelor existente la actualizarea catalogului.
- Separarea datelor nou importate sau neverificate de catalogul aprobat, disponibil aplicației medicale.
- Implementarea unui mecanism central de coordonare a etapelor de extragere, prelucrare, traducere, validare și import, independent de REST API.

În cazul unei erori de import, sistemul trebuie să păstreze integritatea catalogului existent.

**Rezultat funcțional:** Un pipeline ETL complet funcțional, capabil să construiască și să actualizeze controlat o bază de date PostgreSQL unitară și versionată.

## Faza 6: Implementarea REST API-ului, monitorizarea și testarea sistemului

Dezvoltarea unui REST API folosind FastAPI, prin intermediul căruia modulul Python va comunica cu aplicația ASP.NET Core.

REST API-ul va permite:

- Declanșarea operațiilor de import și actualizare a dataseturilor.
- Consultarea stării și a rezultatelor execuțiilor pipeline-ului.
- Accesarea rapoartelor privind calitatea datelor și rezultatele importurilor.
- Consultarea versiunii curente a catalogului medicamentos publicat.
- Verificarea disponibilității serviciului.

**Rezultat funcțional:** Un serviciu Python complet funcțional, modular, testabil și accesibil printr-un REST API documentat, capabil să construiască și să întrețină baza de date farmacologică necesară aplicației MedHub.

## Tehnologii utilizate

| Tehnologie | Rol |
| --- | --- |
| Python | Limbajul de implementare |
| Pandas | Prelucrarea și corelarea datelor tabelare |
| openpyxl | Procesarea fișierelor Excel |
| lxml | Procesarea fișierelor XML |
| zipfile | Procesarea arhivelor ZIP |
| FastAPI | Implementarea REST API-ului |
| Pydantic | Modelarea și validarea datelor API |
| HTTPX | Comunicarea cu serviciile externe |
| Google Cloud Translation Basic API v2 | Traducerea descrierilor farmacologice |
| PostgreSQL | Stocarea catalogului farmacologic |
| Psycopg | Conectarea la baza de date |
| pytest | Testarea automată |
| logging | Înregistrarea operațiilor și erorilor |
| Docker | Containerizarea serviciului |

## Surse de date

- [ANMDMR – Nomenclatorul medicamentelor](https://nomenclator.anm.ro/medicamente)
- [EMA – Substance Management Service](https://spor.ema.europa.eu/)
- [FEST – Norwegian Medical Products Agency](https://www.dmp.no/en/about-us/distribution-of-data-on-medicinal-products/electronic-prescription-support-system-fest)


Catalogul rezultat va include numai medicamentele pentru care pot fi stabilite corespondențe confirmate între sursele utilizate. Sistemul nu garantează acoperirea integrală a pieței farmaceutice și nu înlocuiește evaluarea unui specialist medical.

Utilizarea clinică a informațiilor presupune validarea farmacologică a corespondențelor și a traducerilor, precum și respectarea condițiilor de reutilizare a surselor de date.
