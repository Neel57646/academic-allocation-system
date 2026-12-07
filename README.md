# Northstar Academic Tutor Allocation

Northstar gives a university department one place to see which tutorials need coverage and assign sessional tutors. Tutors can sign in to see their own weekly schedule. The coursework demo uses fictional records and runs locally.

## Run the prototype

Use Python 3.11 or newer. From the folder containing `app.py`, run these commands in Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

On macOS or Linux, use `python3 -m venv .venv` and replace `.\.venv\Scripts\python.exe` with `.venv/bin/python`.

Open [the local portal](http://127.0.0.1:5000). On the first run, the app creates `allocation.db` with demo accounts and tutorial slots. Changes persist in that local file. Set `ALLOCATION_DATABASE` to a new file path for a fresh rehearsal without changing existing allocations.

| Role | Demo email | Demo password |
|---|---|---|
| Department administrator | `admin@example.edu` | `AdminDemo!234` |
| Tutor | `alex@example.edu` | `TutorDemo!234` |

On the dashboard, administrators can create trainer accounts with a name, email and initial password. Administrators and trainers can add a unit with its weekly session details; an administrator then assigns a trainer to that session. Only administrators can create trainer accounts or make allocations.

Keep the demo on localhost using fictional data. Shared hosting would require replacing the demo accounts and adding secure password delivery and reset, HTTPS and login rate limiting.

## System architecture

Flask renders HTML on the server and applies access rules before reading or writing data. SQLite stores the weekly schedule and allocations in one local file. This gives the prototype persistence and database constraints with one service to run. The demo assumes a single recurring weekly timetable with times stored as `HH:MM`.

| Core screen | What the user can do |
|---|---|
| Sign in | Enter a demo account and sign in to the portal |
| Allocation dashboard | Administrators review coverage and create trainers. Tutors see their own schedule. Both roles can add unit sessions |
| Tutorial details | Administrators assign or remove a tutor. An assigned tutor can see the time and room for that slot |

### UML class diagram

```mermaid
classDiagram
  class User {
    int id
    string full_name
    string email
    string password_hash
    string role
  }
  class TutorialSlot {
    int id
    string unit_code
    string unit_name
    string day
    string start_time
    string end_time
    string room
    int max_tutors
  }
  class Allocation {
    int id
    int slot_id
    int tutor_id
    string assigned_at
  }
  TutorialSlot "1" --> "0..*" Allocation : contains
  User "1" --> "0..*" Allocation : receives as tutor
```

### UML sequence diagram

```mermaid
sequenceDiagram
  actor Admin
  participant Browser
  participant Flask as Flask app
  participant DB as SQLite
  Admin->>Browser: Open tutorial details
  Browser->>Flask: GET /slots/{id}
  Flask->>DB: Read slot and authorized roster
  DB-->>Flask: Slot and tutor records
  Flask-->>Browser: Render details and assignment form
  Admin->>Browser: Select a tutor and submit
  Browser->>Flask: POST /slots/{id}/assign with form token
  Flask->>Flask: Validate token and confirm administrator role
  Flask->>DB: Begin write transaction and check tutor, capacity and time
  alt Valid assignment
    Flask->>DB: Insert allocation with bound parameters and commit
    Flask-->>Browser: Redirect to details with confirmation
  else Assignment rejected
    Flask-->>Browser: Redirect to details with reason
  end
```

## Security audit

The AI-assisted review traced request values from the login and allocation routes into SQLite. The server binds email addresses, IDs, roles, times and timestamps using SQLite placeholders. The only composed query text is a fixed weekday sort expression. The schema script and SQL transaction statements are fixed strings. This follows the [OWASP SQL Injection Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/SQL_Injection_Prevention_Cheat_Sheet.html) and the [Python guide to binding values](https://docs.python.org/3/library/sqlite3.html#how-to-use-placeholders-to-bind-values-in-sql-queries).

| Area reviewed | Finding and evidence |
|---|---|
| Account lookup | The login query binds the submitted email. The regression check signs in with an address containing an apostrophe, rejects an incorrect password and confirms the account count stays the same. |
| Slot lookup and allocation writes | IDs and values are bound in slot, tutor, conflict, insert and delete queries. Invalid tutor IDs are rejected before the app can write an allocation. |
| Access control and privacy | The draft allowed tutors to request other slots directly. The updated server checks that the tutor is assigned to the slot, hides the roster from tutors and removes emails from slot details. Regression checks cover access to one's own slot and rejection of unrelated reads and writes. |
| Request protection | Forms use session tokens verified by the server. The app returns HTTP 400 for absent or invalid tokens. Passwords are hashed, and role permissions are checked against the database on each signed-in request. |
| Scheduling integrity | Before writing, the app checks for duplicate assignments, full slots and overlapping times. A single write transaction keeps those checks and the insert consistent. |

### Reproduce the automated checks

On 3 December 2026, all nine tests passed on Python 3.12 with the versions in `requirements.txt`. A separate HTTP check confirmed that `app.py` started, created the SQLite database and served the login page and stylesheet.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

On macOS or Linux, use `.venv/bin/python` for the same command. The checks use temporary databases with fictional records.

### Student manual review record

The assignment requires manual review of all AI-generated code before any production push. Complete this record after reviewing the source and rerunning the relevant checks. Include the reviewer, date, files or commit reviewed, and any findings and fixes.

| Reviewer | Date | Files or commit reviewed | Findings, fixes and verification |
|---|---|---|---|
| Student review | Pending | Pending | Pending |

## Social responsibility statement

For this coursework release, we commit to using fictional accounts and tutorials and to using account and allocation data only to authenticate users and show authorized schedules. The app includes no tracking, advertising or third-party analytics. We keep local database files out of the public repository.

- **Avoid harm (§1.2).** Administrators make allocation decisions, and the app flags capacity and timetable conflicts before saving.
- **Be fair (§1.4).** The app applies the same scheduling rules to every tutor and uses no demographic data or automated ranking.
- **Respect privacy (§1.6) and confidentiality (§1.7).** Tutors see their own schedules. Only administrators can see rosters, and slot pages omit email addresses.

These safeguards support the project's commitment to the [ACM Code of Ethics and Professional Conduct](https://www.acm.org/binaries/content/assets/about/acm-code-of-ethics-and-professional-conduct.pdf).

## AI use and contributions

ChatGPT assisted with the prototype, documentation and automated checks. The GitHub history records the AI-assisted baseline and subsequent changes. Student authors should record the review, fixes and verification they personally performed.
