/* English is the source language. Other languages come from /api/i18n. */

function tr(text) {
  const table = (window.AICC_I18N && window.AICC_I18N.messages) || {};
  const value = table[text];
  return value == null || value === "" ? text : value;
}

function applyI18n(root) {
  const scope = root || document;
  scope.querySelectorAll("[data-i18n]").forEach((el) => {
    const key = el.getAttribute("data-i18n");
    const value = tr(key);
    if (el.tagName === "OPTION" && el.parentElement && el.parentElement.tagName === "DATALIST") {
      el.value = value;
      return;
    }
    el.textContent = value;
  });
  scope.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
    el.setAttribute("placeholder", tr(el.getAttribute("data-i18n-placeholder")));
  });
  scope.querySelectorAll("[data-i18n-title]").forEach((el) => {
    el.title = tr(el.getAttribute("data-i18n-title"));
  });
}

function viewSkill(skill) {
  if (!skill) return skill;
  const pack = window.AICC_I18N && window.AICC_I18N.skills && window.AICC_I18N.skills[skill.id];
  return pack ? Object.assign({}, skill, pack) : skill;
}

function viewAgent(agent) {
  if (!agent) return agent;
  const pack = window.AICC_I18N && window.AICC_I18N.agents && window.AICC_I18N.agents[agent.id];
  return pack ? Object.assign({}, agent, pack) : agent;
}

window.tr = tr;
window.applyI18n = applyI18n;
window.viewSkill = viewSkill;
window.viewAgent = viewAgent;
window.AICC_I18N = window.AICC_I18N || { messages: {}, skills: {}, agents: {} };
