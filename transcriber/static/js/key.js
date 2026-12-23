import { api, localPath } from "./api.js";
import { $, errorLine } from "./ui.js";

$("#key-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const button = $("#key-form button");
  button.disabled = true;
  $("#key-problem").replaceChildren();
  try {
    await api("/session", { method: "POST", json: { key: $("#key").value } });
    location.replace(localPath(new URLSearchParams(location.search).get("next"), location.origin));
  } catch (error) {
    $("#key-problem").replaceChildren(errorLine(error.message));
    $("#key").select();
  } finally {
    button.disabled = false;
  }
});
