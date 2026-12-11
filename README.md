# DBVS EVM (Dual Biometric Voting System — Electronic Voting Machine)

A hybrid hardware-software Electronic Voting Machine (EVM) prototype combining an **Arduino** microcontroller firmware layer with a **Python** desktop application for voter/biometric management, administrative controls, and election oversight.

---

## Project Overview

Based on the repository layout, the system is organized into three main areas:

* **Python Application (`DBVS/Python/`)**: Entry point (`main.py`), UI theming (`theme.py`), biometric/fingerprint operations (`fingerprint_ops.py`), candidate media handling (`candidate_media.py`), persistence (`database.py` and JSON data stores), and role-based modules for Voter/Voting (`vi.py`), Election Commission / Oversight (`eci.py`), and Administration (`admin.py`), plus a Windows launch script (`DBVS.bat`).
* **Arduino Firmware (`DBVS/Arduino/`)**: Hardware sketch (`Arduino.ino`) for interfacing with physical EVM components (such as biometric sensors, buttons/switches, displays, or serial communication with the host).
* **Test Suite (`DBVS/Tests/`)**: Automated test coverage, including `test_dual_fingerprint.py` for dual-fingerprint verification workflows.

---

## Repository Structure

```text
DBVS_EVM/
└── DBVS/
    ├── Arduino/
    │   └── Arduino.ino               # Microcontroller firmware sketch
    ├── Python/
    │   ├── DBVS.bat                  # Windows launcher script
    │   ├── main.py                   # Main Python application entry point
    │   ├── theme.py                  # UI styling and theme definitions
    │   ├── fingerprint_ops.py        # Fingerprint capture, enrollment, and matching logic
    │   ├── candidate_media.py        # Candidate image/media loading and management
    │   ├── database.py               # Data access and persistence layer
    │   ├── vi.py                     # Voter interface / voting workflow module
    │   ├── eci.py                    # Election authority / ECI workflow module
    │   ├── admin.py                  # Administrative management module
    │   ├── candidates.json           # Candidate records
    │   ├── voters.json               # Registered voter records
    │   ├── voted.json                # Vote status / turnout tracking data
    │   ├── votes.json                # Recorded vote data
    │   ├── assets/
    │   │   ├── dbvs_logo.png
    │   │   └── dbvs_logo_original.png
    │   └── candidates/
    │       ├── A.webp
    │       ├── B.webp
    │       ├── C.webp
    │       └── D.webp
    └── Tests/
        └── test_dual_fingerprint.py  # Dual-fingerprint unit/integration tests
```

---

## Getting Started

### Prerequisites

* **Python**: Python 3.13+ recommended along with required third-party packages (check imports in `DBVS/Python/*.py`).
* **Arduino IDE / CLI**: Required to compile and flash `DBVS/Arduino/Arduino.ino` onto your target board and wire up connected sensors/peripherals.

### Running the Python Application

1. Navigate to `DBVS/Python/`.
2. Launch using the batch script on Windows or run `main.py` directly:

   ```bash
   # On Windows
   DBVS.bat

   # Or directly with Python
   python main.py
   ```

### Running Tests

Run the test suite from the project root:

```bash
python -m unittest discover -s DBVS/Tests
```

---

## Data & Configuration Notes

* **JSON Data Stores (`candidates.json`, `voters.json`, `voted.json`, `votes.json`)**: Store election entities and state in `DBVS/Python/`. Back up or reset these files carefully before starting a fresh election cycle or test run.
* **Candidate & Brand Assets**: Candidate portraits/symbols (`A.webp`–`D.webp`) live under `DBVS/Python/candidates/`, and branding graphics reside in `DBVS/Python/assets/`.

---

## Security & Privacy Considerations

* Biometric templates, voter rolls, and vote records are sensitive. Avoid committing real personal data, live biometric templates, or production election results to version control.
* Ensure vote storage and voter-eligibility tracking (`votes.json` / `voted.json` / `database.py`) align with privacy and ballot-secrecy requirements for demonstrations or deployments.