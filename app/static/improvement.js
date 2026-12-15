const releaseStatus = document.getElementById("release-status");
const candidateList = document.getElementById("candidates");

function sessionBody(extra = {}) {
  return {session_id: sessionInput.value.trim(), ...extra};
}

function releaseAction(path, extra) {
  return request(path, sessionBody(extra));
}

function showScore(report) {
  const box = document.createElement("details");
  box.append(element("summary", `${report.mode} · ${report.provider ? report.provider + "/" : ""}${report.model}`));
  const fields = ["passed_cases", "correct_outcomes", "correct_handoffs", "unsupported_claims"];
  for (const [version, counts] of [[report.base_version, report.baseline], [report.candidate_version, report.revision]]) {
    box.append(element("strong", version));
    box.append(element("p", fields.map((key) => `${key.replaceAll("_", " ")}: ${counts[key]}`).join(" · ")));
    for (const row of counts.cases.filter((item) => !item.passed)) {
      box.append(element("p", `${row.id}: ${[...row.failures, ...row.violations].join(", ")}`));
    }
  }
  return box;
}

async function renderCandidates(sessionId) {
  try {
    const candidates = await request(`/api/candidates?session_id=${encodeURIComponent(sessionId)}`);
    if (sessionId !== sessionInput.value.trim()) return;
    candidateList.replaceChildren();
    for (const candidate of candidates) {
      const card = element("article", "", "event-card");
      const report = candidate.report;
      const evidence = candidate.evidence.customer;
      card.append(
        element("strong", `${candidate.version} · ${candidate.status}`),
        element("p", candidate.expected_change),
        element("pre", candidate.diff),
      );
      if (evidence) {
        const link = element("a", evidence.detail.text);
        link.href = `#event-${evidence.id}`;
        card.append(link);
      }
      if (report?.error) card.append(element("p", report.error));
      else if (report) card.append(showScore(report));
      if (["proposed", "failed", "rejected", "passed"].includes(candidate.status)) {
        card.append(actionButton("Run replay", "/api/replay", {candidate_id: candidate.id}));
        card.append(actionButton("Simulate replay outage", "/api/replay", {candidate_id: candidate.id, fail_replay: true}));
      }
      if (candidate.status === "analysis_failed") {
        card.append(actionButton("Retry analysis", "/api/analysis", {}));
      }
      if (candidate.status === "passed") {
        card.append(actionButton("Approve for new sessions", "/api/approve", {candidate_id: candidate.id}));
      }
      if (["pending", "drafting"].includes(candidate.status)) {
        if (candidate.status === "pending") card.append(actionButton("Retry pending replay", "/api/replay", {candidate_id: candidate.id}));
        setTimeout(() => renderCandidates(sessionId), 800);
      }
      candidateList.append(card);
    }
  } catch (error) {
    releaseStatus.textContent = error.message;
  }
}

function actionButton(text, path, extras) {
  const button = element("button", text, "quiet");
  button.onclick = () => handleRelease(path, extras, button);
  return button;
}

async function handleRelease(path, extras = {}, button) {
  if (!sessionInput.value.trim()) return;
  if (button) button.disabled = true;
  try {
    const result = await releaseAction(path, extras);
    releaseStatus.textContent = result.error || (result.active ? `Active for new sessions: ${result.active}` :
      result.diagnosis ? `Diagnosis: ${result.diagnosis.reason.replaceAll("_", " ")}` :
        "Replay queued. This session remains pinned to its starting version.");
    await renderCandidates(sessionInput.value.trim());
  } catch (error) {
    releaseStatus.textContent = error.message;
  } finally {
    if (button) button.disabled = false;
  }
}

document.addEventListener("session-reviewed", (event) => renderCandidates(event.detail));
document.getElementById("analyze").onclick = (event) => handleRelease("/api/analysis",
  {fixture: document.getElementById("analysis-fault").checked ? "unavailable" : null}, event.target);
document.getElementById("overbroad").onclick = (event) => handleRelease("/api/analysis", {fixture: "overbroad"}, event.target);
document.getElementById("rollback").onclick = (event) => handleRelease("/api/rollback", {}, event.target);
