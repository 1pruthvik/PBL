# UCI Student Performance numeric subset

`uci-student-performance-por-numeric.csv` is a derived, intentionally narrow feature subset of the Portuguese-course (`student-por.csv`) table from the UCI Machine Learning Repository Student Performance dataset (dataset 320): https://archive.ics.uci.edu/dataset/320/student+performance

The original UCI dataset is distributed under CC BY 4.0: https://creativecommons.org/licenses/by/4.0/. Original paper: P. Cortez and A. Silva, “Using data mining to predict secondary school student performance,” 2008. Attribution to the original dataset authors and UCI is required when redistributing this derived subset.

This subset contains only `age`, `studytime`, `failures`, `absences`, and `passed`. `passed` is derived as `G3 >= 10`; raw `G3`, `G1`, `G2`, and all other source columns are omitted. It contains no direct student identifiers. The file was sourced from a GitHub mirror whose README attributes the underlying data to UCI (`bengruher/Student-Performance-Prediction`, `data/student-por.csv`); the derived subset is provided here so runs do not require network access.

The CSV SHA-256 is `6592882127c16155b0b7105a699dae95b9285ad5b456246c7c27536d41d019db`. Do not treat this small convenience subset as representative of modern school populations or as suitable for student-level decisions.
