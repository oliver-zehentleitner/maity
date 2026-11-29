### Changed

- web: the Runners page offers **Pair a runner** as one button at its head, like **Join an agent**
  on the Agents page (tsk-raghxwjf3e0e). The pairing form stays closed until the button is
  pressed; it opens at once while no runner is paired yet (also when the last one is removed),
  and at `/runners/pair`, where the
  header's **+** › **Runner** and a project's **Pair one on the Runners page** now lead. The
  button says whether the form is open, the focus goes into it, and **Cancel** closes it. The
  address follows: opened by the button it is `/runners/pair`, closed `/runners`, so **+** ›
  **Runner** opens the form again after a **Cancel**.
