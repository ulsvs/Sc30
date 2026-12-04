# 8. Offline installation (no administrator rights)

## 8.1 Dependencies (versions used for the recorded test run)
| package | version | needed for |
|---|---|---|
| Python | 3.13.x (3.11+ supported) | all |
| numpy | 2.5.3 | engine (only engine dependency) |
| openpyxl | 3.1.5 | XLSX import/export |
| matplotlib | 3.11.2 | GUI plots, PDF report |
| PySide6 (LGPL) | 6.12.1 | desktop GUI |
| pytest | 9.1.1 | tests only |
| requests | ≥2.28 | Level 3 Teamcenter adapter only (existing tool) |
See `requirements-dmm.txt`. On Linux, Qt needs system libraries such as libEGL/libGL
(present on normal desktops).

## 8.2 Build an offline wheelhouse (on a connected machine with the same OS/Python)
```
python -m pip download -r requirements-dmm.txt -d wheelhouse
```
Transfer `wheelhouse/` and the project folder through the approved media process.

## 8.3 Install on the isolated workstation (user level)
```
python -m venv %USERPROFILE%\dmm-venv            (Linux: python3 -m venv ~/dmm-venv)
%USERPROFILE%\dmm-venv\Scripts\activate
pip install --no-index --find-links wheelhouse -r requirements-dmm.txt
cd Sc30
python -m pytest -q tests_dmm                       # verifies the installation
python -m dmm gui example.db
```
No internet, cloud service or administrator right is required. Data stay in the local
SQLite file chosen by the user.

## 8.4 Database initialisation
The schema is created automatically when a database file is opened
(`python -m dmm import new.db …` or the GUI). Back up with `Store.backup()` or by copying
the closed `.db` file.
