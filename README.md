# MedHub - Sistem de Management Medical și Detectare a Interacțiunilor Medicamentoase

Acest proiect reprezintă lucrarea mea de licență (Anul 3, Informatică) și este o platformă HealthTech completă, dezvoltată în ecosistemul .NET, destinată medicilor pentru gestionarea sigură și eficientă a pacienților.

Platforma rezolvă problema fragmentării datelor medicale și previne erorile de medicație prin analizarea în timp real a schemelor de tratament, avertizând medicul în cazul unor potențiale interacțiuni periculoase între medicamente.

##  Funcționalități Principale

1.  **Sistem Inteligent de Avertizare (DDI - Drug-Drug Interactions)**
    *   Verifică în timp real medicamentul nou prescris cu istoricul activ al pacientului (inclusiv medicamente prescrise de alți medici).
    *   Sistem de alerte vizuale (Galben = Moderat, Roșu = Contraindicat) cu detalii specifice despre riscuri.

2.  **Generare PDF pentru Schema de Tratament**
    *   Transformă datele într-un orar zilnic clar pentru pacient (Dimineața, Prânz, Seara), eliminând rețetele scrise de mână indescifrabile.

3.  **Dosar Electronic Centralizat (EHR)**
    *   Acces instant la date biometrice, alergii și istoric medical complet.
    *   Implementarea principiului *Soft Delete* pentru a păstra trasabilitatea exactă a tratamentelor anterioare (inclusiv data și motivul opririi).

4.  **Colaborare Interdisciplinară (Smart Alerts)**
    *   Sistem de notificări interne prin care medicii sunt alertați automat doar atunci când schema de tratament pe care au prescris-o este influențată de prescripția unui alt specialist.

## Stack Tehnologic și Arhitectură

Aplicația este construită pe o arhitectură robustă, centrată pe securitate, utilizând următoarele tehnologii:

*   **Backend:** C#, ASP.NET Core 8, Web API
*   **Bază de date:** Microsoft SQL Server
*   **ORM:** Entity Framework Core
*   **Securitate:** 
    *   `JWT (JSON Web Tokens)` cu Access & Refresh Tokens.
    *   `AES-256` pentru criptarea datelor sensibile (ex. CNP) la repaus (*Data at Rest*).
    *   `Argon2` pentru hashing-ul securizat al parolelor.
    *   Autorizare bazată pe politici (Policy-Based Authorization / ABAC) pentru controlul accesului granular (ex. consimțământ via PIN temporar).
*   **Integrare Externă:** Apeluri HTTP via `HttpClient` către API-ul NLM (National Library of Medicine) / DrugBank pentru baza globală de cunoștințe farmacologice.

## Structura Bazei de Date (Cele 3 Domenii Core)

Baza de date relațională este împărțită logic pentru a asigura performanța și integritatea datelor:

1.  **Domeniul Nomenclatorului Local (Dicționar Static, ANMDMR)**
    *   `MedicamenteComerciale` (Ce se vinde în farmacie, ex. Aspirin Cardio)
    *   `SubstanteActive` (Substanța chimică de bază, ex. Acid Acetilsalicilic)
    *   *Tabel de legătură:* Maparea produsului comercial cu substanța activă (Codul internațional ATC).

2.  **Domeniul Operațional (Date Generate)**
    *   `Medici` și `Pacienti` (Identități protejate criptografic).
    *   `Tratamente` (Legătura dintre pacient și schema curentă, gestionată cu versionare).
    *   `Notificari` (Mesageria internă).

3.  **Domeniul de Audit și Conformitate**
    *   `AuditLogs`: Înregistrarea imuabilă a fiecărei accesări a dosarului și deciziilor luate în platformă (cerinta bazata pe HIPAA/GDPR compliance).

##  Fluxul Tehnic de Validare a Prescripției

1.  Medicul caută un produs în `MedicamenteComerciale`.
2.  Sistemul extrage automat `SubstantaActiva` aferentă.
3.  Sistemul scanează tabela `Tratamente` pentru a identifica substanțele active curente ale pacientului.
4.  Backend-ul execută un call API către serviciul extern (NLM) transmițând setul de substanțe implicate.
5.  Interfața procesează răspunsul (JSON) și afișează blocajul (modal) sau permite salvarea în baza de date.

## Principiile de Securitate Implementate (Medical-Grade)

Conformitatea cu reglementările de prelucrare a datelor cu caracter special a fost prioritară:

*   **Never roll your own crypto:** Folosirea exclusivă a standardelor de industrie aprobate (NIST).
*   **Data at Rest:** Criptarea asimetrică a coloanelor critice înainte de stocare, prevenind compromiterea datelor în cazul accesului fizic neautorizat la baza de date.
*   **Data in Transit:** Forțarea conexiunilor HTTPS (TLS 1.3).
*   **MFA (Multi-Factor Authentication):** Integram un mecanism TOTP (Time-based One-Time Password) pentru a asigura identitatea medicilor la logare.

