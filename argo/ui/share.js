"use strict";
const $ = id => document.getElementById(id);
let token = "", epoch = 0;
function closeSession(message) {
  token = "";
  epoch++;
  $("view").hidden = $("lock").hidden = $("reply").hidden = true;
  $("messages").replaceChildren();
  $("comments").replaceChildren();
  $("reply").reset();
  $("login").hidden = false;
  $("sync").textContent = message;
}
function display(container, rows) {
  const nodes = rows.map(row => {
    const p = document.createElement("p");
    const name = document.createElement("strong");
    name.textContent = row.author || row.role;
    p.append(name, document.createElement("br"), row.message || row.content);
    return p;
  });
  $(container).replaceChildren(...nodes);
}
async function sync(comment) {
  const ticket = ++epoch;
  const headers = {Authorization: "Bearer " + token, "Content-Type": "application/json"};
  const options = {headers, redirect:"error", signal:AbortSignal.timeout(10000)};
  try {
    if (comment) {
      const response = await fetch("/comment", {...options, method:"POST", body: JSON.stringify(comment)});
      if (!response.ok) throw Error();
      if (epoch !== ticket) return;
      $("reply").reset();
    }
    const result = await fetch("/thread", options);
    if (!result.ok) throw Error();
    const data = await result.json();
    if (epoch !== ticket) return;
    $("login").hidden = true;
    $("view").hidden = $("lock").hidden = false;
    $("reply").hidden = data.role !== "commenter";
    $("sync").textContent = data.viewer + " · " + data.role;
    display("messages", data.messages);
    display("comments", data.comments);
  } catch {
    if (epoch === ticket) closeSession("Disconnected · check access before retrying");
  }
}
$("login").onsubmit = event => {
  event.preventDefault();
  token = $("key").value;
  $("key").value = "";
  sync();
};
$("lock").onclick = () => closeSession("Locked");
$("reply").onsubmit = async event => {
  event.preventDefault();
  const button = $("reply").querySelector("button");
  if (button.disabled) return;
  button.disabled = true;
  await sync({message: $("reply").querySelector("textarea").value, nonce: crypto.randomUUID()});
  button.disabled = false;
};
setInterval(() => { if (token && !$("reply").querySelector("button").disabled) sync(); }, 5000);
