document.addEventListener("DOMContentLoaded", startPage);

function startPage() {
  // on the whole page, so forms added later work too
  document.addEventListener("submit", submitForm);
  connectLocationButton();
  connectSuggestButtons();
  fillAnimalLists();
  connectBrowsePage();
  showSignedInContent();
  showAdminPage();
}


// ----- talking to the server -----

// posts data, or just fetches when there is none
async function sendToServer(address, data) {
  const options = data ? { method: "POST", body: data } : {};
  const response = await fetch(address, options);
  const reply = await response.json().catch(() => ({}));

  if (!response.ok) {
    const error = new Error(reply.error || "Something went wrong.");
    error.field = reply.field;
    throw error;
  }
  return reply;
}


// ----- forms -----
// data-api: server address. data-then: next step. data-confirm: question to ask first.
// a button can set its own.

const NEXT_STEPS = {
  showCodeStep(reply) {
    document.getElementById("report-section").hidden = true;
    document.getElementById("code-section").hidden = false;
    document.querySelector("#code-section [name=account_number]").value = reply.account_number;
  },

  goToMatches() {
    location.href = "matches.html";
  },

  reloadPage() {
    location.reload();
  },

  showResults(reply) {
    const status = document.getElementById("results-status");
    if (reply.total === 0) {
      status.textContent = "No reports found. Try a wider search distance or fewer filters.";
    } else {
      const found = reply.total === 1 ? "1 report found." : `${reply.total} reports found.`;
      status.textContent = `${found} Page ${reply.page} of ${reply.pages}.`;
    }

    // AI sorts only when signed in
    document.body.classList.toggle("signed-in", reply.signed_in);
    document.body.classList.toggle("signed-out", !reply.signed_in);
    const sort = document.querySelector("#filter-form [name=sort]");
    for (const option of sort.querySelectorAll("[data-ai]")) {
      option.hidden = !reply.signed_in;
    }
    sort.value = reply.sort;

    document.getElementById("report-list").innerHTML = reply.reports.map(browsedReportHtml).join("");
    document.getElementById("pager").innerHTML = pagerHtml(reply.page, reply.pages);

    const results = document.getElementById("results-section");
    if (results.getBoundingClientRect().top < 0) {
      results.scrollIntoView();
    }
  },
};

async function submitForm(event) {
  event.preventDefault();

  const form = event.target;
  const button = event.submitter;
  const settings = button && button.dataset.api ? button.dataset : form.dataset;
  const message = form.querySelector(".message");

  if (settings.confirm && !confirm(settings.confirm)) {
    return;
  }

  try {
    // the button's name and value go too, such as decision=confirmed
    const reply = await sendToServer(settings.api, new FormData(form, button));
    showMessage(message, reply.message || "");

    const nextStep = NEXT_STEPS[settings.then];
    if (nextStep) {
      nextStep(reply);
    }
  } catch (error) {
    showMessage(message, error.message, true);

    const field = form.elements[error.field];
    if (field && field.focus) {
      field.focus();
    }
  }
}

// for form messages and suggestion boxes
function showMessage(box, text, isError = false) {
  const kind = box.classList.contains("suggestions") ? "suggestions" : "message";
  box.className = isError ? `${kind} error` : kind;
  box.textContent = text;
}

function connectLocationButton() {
  const button = document.getElementById("use-location");
  if (!button) {
    return;
  }

  button.addEventListener("click", () => {
    navigator.geolocation.getCurrentPosition(fillLocation, locationRefused);
  });
}

function fillLocation(position) {
  const latitude = position.coords.latitude.toFixed(5);
  const longitude = position.coords.longitude.toFixed(5);
  document.querySelector("[name=location]").value = `${latitude}, ${longitude}`;
}

function locationRefused() {
  alert("Location access was not allowed. Type a city or coordinates instead.");
}


// ----- species and breed lists, and suggestions from a photo -----

let breedLists = {};

async function fillAnimalLists() {
  const speciesList = document.getElementById("species-list");
  if (!speciesList) {
    return;
  }

  breedLists = (await sendToServer("/api/animals")).breeds;
  speciesList.innerHTML = optionsHtml(Object.keys(breedLists));

  // breeds of the species typed in the same form
  const breed = document.querySelector("[name=breed]");
  breed.addEventListener("focus", () => {
    const species = breed.form.elements.species.value.trim().toLowerCase();
    document.getElementById("breed-list").innerHTML = optionsHtml(breedLists[species] || []);
  });
}

function optionsHtml(names) {
  return names.map((name) => `<option value="${escapeHtml(name)}">`).join("");
}

// data-suggest="species" or "breed": ask the AI about the first photo.
// suggestions go in the box after the button.
function connectSuggestButtons() {
  for (const button of document.querySelectorAll("[data-suggest]")) {
    const what = button.dataset.suggest;
    const form = button.form;
    const box = button.nextElementSibling;

    button.addEventListener("click", async () => {
      const photo = form.elements.photo.files[0];
      if (!photo) {
        showMessage(box, "Choose a photo below first.", true);
        return;
      }

      const data = new FormData();
      data.append("what", what);
      data.append("species", form.elements.species.value);
      data.append("photo", photo);
      showMessage(box, "Looking at the photo...");

      try {
        const reply = await sendToServer("/api/suggest", data);
        box.innerHTML = "Suggestions: " + reply.suggestions.map(suggestionHtml).join(" ");
      } catch (error) {
        showMessage(box, error.message, true);
      }
    });

    // picking one fills the field, which can still be changed
    box.addEventListener("click", (event) => {
      if (event.target.dataset.pick) {
        form.elements[what].value = event.target.dataset.pick;
      }
    });
  }
}

function suggestionHtml(suggestion) {
  const name = escapeHtml(suggestion.name);
  return `<button type="button" class="suggestion" data-pick="${name}">${name} (${percentText(suggestion.share)})</button>`;
}


// ----- browse page -----

function connectBrowsePage() {
  const form = document.getElementById("filter-form");
  if (!form) {
    return;
  }

  // fields clear just after this event, so search on the next tick
  form.addEventListener("reset", () => setTimeout(() => form.requestSubmit()));
  form.elements.sort.addEventListener("change", () => form.requestSubmit());
  form.requestSubmit();
}

function browsedReportHtml(item) {
  const contact = contactSectionHtml(item.contacts, "This poster has not made their contact details public.");
  const distance = item.miles === null ? "" : `${item.miles.toFixed(1)} miles away`;

  return cardHtml(item.report, {
    moreDetails: [distance],
    badge: item.scores ? `${percentText(item.scores.score)} match` : "",
    body: scoresHtml(item) + reportHtml(item.report, { withTitle: false, firstPhoto: false, between: contact }),
  });
}

function scoresHtml(item) {
  if (!item.scores) {
    return reasonsHtml(item.explanation);
  }

  const parts = [["photos", item.scores.image], ["written description", item.scores.text], ["details", item.scores.attribute]]
    .filter(([label, score]) => score !== null)
    .map(([label, score]) => `${label} ${percentText(score)}`);

  return `<p class="score">AI match rating: ${percentText(item.scores.score)} (${parts.join(", ")})</p>${reasonsHtml(item.explanation)}`;
}

// page buttons submit the search again with a page number
function pagerHtml(page, pages) {
  if (pages <= 1) {
    return "";
  }

  const button = (number, label) =>
    `<button type="submit" form="filter-form" name="page" value="${number}" class="secondary">${label}</button>`;

  return [
    page > 1 ? button(page - 1, "Previous page") : "",
    `<span>Page ${page} of ${pages}</span>`,
    page < pages ? button(page + 1, "Next page") : "",
  ].join("");
}


// ----- my report and matches pages -----

async function showSignedInContent() {
  const reportBox = document.getElementById("my-report");
  const matchList = document.getElementById("match-list");
  if (!reportBox && !matchList) {
    return;
  }

  const page = await sendToServer("/api/my");
  const signedIn = Boolean(page.report);
  document.body.classList.add(signedIn ? "signed-in" : "signed-out");
  if (!signedIn) {
    return;
  }

  if (reportBox) {
    const contacts = "<h2>My contact details</h2>" + contactsHtml(page.contacts, true);
    reportBox.innerHTML = reportHtml(page.report, { between: contacts });
    fillEditForm(page.report);
  }

  if (matchList) {
    matchList.innerHTML = matchesHtml(page.matches, page.report);
  }
}

function fillEditForm(report) {
  const form = document.getElementById("edit-form");
  const values = {
    report_title: report.title,
    species: report.species,
    breed: report.breed,
    weight: report.weight,
    sex: report.sex,
    location: `${report.latitude.toFixed(5)}, ${report.longitude.toFixed(5)}`,
    last_seen_at: localDateTime(report.lostorfoundat),
    colors: report.colors.join(", "),
    markings: report.markings.join(", "),
    details: report.description,
  };

  for (const [name, value] of Object.entries(values)) {
    form.elements[name].value = value ?? "";
  }
}

// "YYYY-MM-DDTHH:MM" in local time, for a datetime-local field
function localDateTime(text) {
  const date = new Date(text);
  date.setMinutes(date.getMinutes() - date.getTimezoneOffset());
  return date.toISOString().slice(0, 16);
}

function matchesHtml(matches, ownReport) {
  if (matches.length === 0) {
    return "<li>No strong matches yet. An email will be sent if a new report looks like a match.</li>";
  }
  return matches.map((match) => matchHtml(match, ownReport)).join("");
}

// opens to their report next to yours
function matchHtml(match, ownReport) {
  const contact = contactSectionHtml(match.contacts, "This poster's contact details are in your match notification email.");

  const body = `
    <p class="score">Match score: ${percentText(match.score)}</p>
    ${reasonsHtml(match.explanation)}
    <div class="side-by-side">
      <div><h3>Their report</h3>${reportHtml(match.report, { withTitle: false, firstPhoto: false, between: contact })}</div>
      <div><h3>Your report</h3>${reportHtml(ownReport)}</div>
    </div>
    ${decisionHtml(match)}`;

  return cardHtml(match.report, {
    moreDetails: [`${match.miles.toFixed(1)} miles away`],
    badge: `${percentText(match.score)} match`,
    body,
  });
}

function decisionHtml(match) {
  if (match.decision === "confirmed") {
    return "<p>You marked this as a possible match. Your contact details were sent to the other poster.</p>";
  }

  return `
    <form data-api="/api/my/decide" data-then="reloadPage">
      <input type="hidden" name="other_post_id" value="${match.report.postid}">
      <div class="button-row">
        <button type="submit" name="decision" value="confirmed">This may be the same pet</button>
        <button type="submit" name="decision" value="rejected" class="secondary"
          data-api="/api/my/decide" data-then="reloadPage" data-confirm="Hide this match for good?">Not a match</button>
      </div>
      <p class="message" role="alert"></p>
    </form>`;
}


// ----- admin page -----

async function showAdminPage() {
  const list = document.getElementById("admin-reports");
  if (!list) {
    return;
  }

  let page;
  try {
    page = await sendToServer("/api/admin");
  } catch (error) {
    // signed in, but not as an admin
    document.body.classList.add("signed-out");
    showMessage(document.querySelector(".when-signed-out .message"), error.message, true);
    return;
  }

  const signedIn = Boolean(page.reports);
  document.body.classList.add(signedIn ? "signed-in" : "signed-out");
  if (!signedIn) {
    return;
  }

  list.innerHTML = page.reports.map(moderatedReportHtml).join("") || "<li>There are no reports.</li>";
  document.getElementById("admin-history").innerHTML =
    page.history.map(historyHtml).join("") || "<li>Nothing has been moderated yet.</li>";
}

function moderatedReportHtml(item) {
  const report = item.report;
  const buttons = {
    active: `<button type="submit" name="action" value="hide">Hide</button>`,
    hidden: `<button type="submit" name="action" value="unhide">Show again</button>`,
  };
  const contact = `<h3>Contact</h3>${contactsHtml(item.contacts, true)}`;

  const body = `
    <p class="score">Report ${report.postid}, posted ${dateTimeText(report.createdat)}</p>
    ${reportHtml(report, { withTitle: false, firstPhoto: false, between: contact })}
    <form data-api="/api/admin/moderate" data-then="reloadPage">
      <input type="hidden" name="post_id" value="${report.postid}">
      <div class="button-row">
        ${report.resolvedat ? "" : buttons[report.status] || ""}
        <button type="submit" name="action" value="delete" class="secondary"
          data-api="/api/admin/moderate" data-then="reloadPage"
          data-confirm="Delete this report and its account? This cannot be undone.">Delete</button>
      </div>
      <p class="message" role="alert"></p>
    </form>`;

  return cardHtml(report, { moreDetails: [`report ${report.postid}`], badge: statusText(report), body });
}

function historyHtml(action) {
  return `<li>${dateTimeText(action.actionat)}: ${escapeHtml(action.target)} ${escapeHtml(action.actiontype)}</li>`;
}


// ----- report cards -----
// collapsed: small photo, title, key details. open: the photo grows in place, the body below.

function cardHtml(report, { moreDetails = [], badge = "", body = "" }) {
  const isLost = report.posttype === "lost";
  const keyDetails = [
    `${isLost ? "Lost" : "Found"} ${report.species}`,
    report.breed,
    `${isLost ? "last seen" : "found"} ${dateText(report.lostorfoundat)}`,
    ...moreDetails,
  ];
  const photo = report.photos.length
    ? `<img class="card-photo" src="${escapeHtml(report.photos[0])}" alt="${altText(report)}" loading="lazy">`
    : "";

  return `
    <li>
      <details class="report-card">
        <summary>
          ${photo}
          <span class="summary-text">
            <strong>${escapeHtml(report.title)}</strong>
            <span>${escapeHtml(keyDetails.filter(Boolean).join(" · "))}</span>
          </span>
          ${badge ? `<span class="rating">${escapeHtml(badge)}</span>` : ""}
        </summary>
        ${body}
      </details>
    </li>`;
}

// withTitle, firstPhoto: off inside a card, whose summary shows them.
// between: HTML after the main details, before the lesser ones.
function reportHtml(report, { withTitle = true, firstPhoto = true, between = "" } = {}) {
  const isLost = report.posttype === "lost";

  const rows = [
    ["Status", statusText(report)],
    ["Species", report.species],
    ["Breed", report.breed],
    ["Colors", report.colors.join(", ")],
    ["Markings", report.markings.join("; ")],
    ["Weight", report.weight ? `${report.weight} lb` : ""],
    ["Sex", report.sex],
    [isLost ? "Last seen" : "Found", dateTimeText(report.lostorfoundat)],
    ["Location", locationText(report)],
    ["Details", report.description],
  ];
  const lesserRows = [
    ["Type", isLost ? "Lost pet" : "Found pet"],
    ["AI species guesses", guessesText(report.ai_species)],
    ["AI breed guesses", guessesText(report.ai_breeds)],
  ];

  const photos = report.photos
    .slice(firstPhoto ? 0 : 1)
    .map((address) => `<img src="${escapeHtml(address)}" alt="${altText(report)}" loading="lazy">`)
    .join("");

  const title = withTitle ? `<h2>${escapeHtml(report.title)}</h2>` : "";
  return `${title}${photos}${detailsHtml(rows, "details")}${between}${detailsHtml(lesserRows, "details lesser")}`;
}

function detailsHtml(rows, className) {
  const items = rows
    .filter(([label, value]) => value)
    .map(([label, value]) => `<dt>${label}</dt><dd>${escapeHtml(value)}</dd>`)
    .join("");
  return `<dl class="${className}">${items}</dl>`;
}

// one line per reason, such as "+ Colors: black". the sign gets its own column.
function reasonsHtml(text) {
  if (!text) {
    return "";
  }
  const items = text
    .split("\n")
    .map((line) => `<li><span class="sign">${escapeHtml(line[0])}</span><span>${escapeHtml(line.slice(2))}</span></li>`)
    .join("");
  return `<ul class="reasons">${items}</ul>`;
}

function contactSectionHtml(contacts, textWhenNone, withVisibility = false) {
  if (contacts.length === 0) {
    return `<p>${textWhenNone}</p>`;
  }
  return `<h3>Contact</h3>${contactsHtml(contacts, withVisibility)}`;
}

const VISIBILITY_TEXT = {
  public: "Public: shown with the report",
  email_only: "Private: shared only with posters whose report matches",
};

function contactsHtml(contacts, withVisibility = false) {
  const items = contacts
    .map((contact) => {
      const type = contact.type === "email" ? "Email" : "Phone";
      const value = contact.type === "phone" ? phoneText(contact.value) : contact.value;
      const visibility = withVisibility ? ` <span class="optional">(${VISIBILITY_TEXT[contact.visibility]})</span>` : "";
      return `<li>${type}: ${escapeHtml(value)}${visibility}</li>`;
    })
    .join("");
  return `<ul>${items}</ul>`;
}


// ----- text -----

function escapeHtml(text) {
  return String(text ?? "").replace(/[&<>"']/g, (character) => `&#${character.charCodeAt(0)};`);
}

function altText(report) {
  return escapeHtml(report.ai_description || `Photo for the report ${report.title}`);
}

function statusText(report) {
  if (report.resolvedat) {
    return "Closed: the pet is home";
  }
  const statuses = { unverified: "Not verified yet", hidden: "Hidden by a moderator" };
  return statuses[report.status] || "";
}

// such as "Beagle (60%), Basset Hound (40%)"
function guessesText(guesses) {
  return guesses.map(([name, share]) => `${name} (${percentText(share)})`).join(", ");
}

// such as "Towson, MD 21204" over "39.41° N, 76.60° W"
function locationText(report) {
  const latitude = `${Math.abs(report.latitude).toFixed(2)}° ${report.latitude < 0 ? "S" : "N"}`;
  const longitude = `${Math.abs(report.longitude).toFixed(2)}° ${report.longitude < 0 ? "W" : "E"}`;
  return report.place ? `${report.place}\n${latitude}, ${longitude}` : `${latitude}, ${longitude}`;
}

// such as "(410) 555-0101". non-US numbers unchanged.
function phoneText(number) {
  const us = number.match(/^\+?1?(\d{3})(\d{3})(\d{4})$/);
  return us ? `(${us[1]}) ${us[2]}-${us[3]}` : number;
}

// such as "Nov 28, 2026, 10:33 PM"
function dateTimeText(text) {
  return new Date(text).toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" });
}

// such as "Nov 28, 2026"
function dateText(text) {
  return new Date(text).toLocaleDateString("en-US", { dateStyle: "medium" });
}

function percentText(share) {
  return `${Math.round(share * 100)}%`;
}
