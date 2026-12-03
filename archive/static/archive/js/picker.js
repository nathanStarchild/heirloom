/*
 * Tom Select pickers backed by the app's search and create endpoints.
 *
 * A picker is a <select data-picker> with data-search-url, data-create-url
 * and data-create-kind ("name" or "person"). Search results are
 * {id, text, aliases?}. Named records are created immediately; people are
 * created through #person-create-modal, which warns about possible matches.
 */
(function () {
  "use strict";

  const render = {
    option(data, escape) {
      const aliases = data.aliases
        ? `<div class="small text-body-secondary">Also known as ${escape(data.aliases)}</div>`
        : "";
      return `<div>${escape(data.text)}${aliases}</div>`;
    },
    option_create(data, escape) {
      return `<div class="create">Add <strong>${escape(data.input)}</strong>…</div>`;
    },
  };

  function errorText(errors) {
    return Object.values(errors || {})
      .flat()
      .map((error) => error.message)
      .join(" ");
  }

  function createNamed(url, input, done) {
    fetchJSON(url, { data: { name: input } })
      .then((response) => {
        if (response.ok) {
          done(response.data);
        } else {
          if (response.data) {
            showMessage(errorText(response.data.errors) || "Could not save.", "error");
          }
          done(null);
        }
      })
      .catch(() => done(null));
  }

  function createPerson(url, input, done) {
    const modalEl = document.getElementById("person-create-modal");
    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    const $modal = $(modalEl);
    const $form = $modal.find("form");
    const $inputs = $modal.find("input");
    const $first = $modal.find('[name="first_name"]');
    const $last = $modal.find('[name="last_name"]');
    const $matches = $modal.find(".person-matches");
    const $matchList = $modal.find(".person-match-list");
    const $anyway = $modal.find(".person-create-anyway");
    const $submit = $modal.find(".person-create-submit");
    const $buttons = $modal.find(".person-create-submit, .person-create-anyway");
    const matchesById = new Map();
    let result = null;
    let busy = false;

    function clearErrors() {
      $inputs.removeClass("is-invalid");
      $modal.find(".invalid-feedback").remove();
    }

    function hideMatches() {
      $matches.addClass("d-none");
      $anyway.addClass("d-none");
      $submit.removeClass("d-none");
      $matchList.empty();
      matchesById.clear();
    }

    function showErrors(errors) {
      for (const [field, fieldErrors] of Object.entries(errors)) {
        const $input = $modal.find(`[name="${field}"]`);
        const text = fieldErrors.map((error) => error.message).join(" ");
        if ($input.length) {
          $input.addClass("is-invalid");
          $input.after($('<div class="invalid-feedback"></div>').text(text));
        } else {
          showMessage(text, "error");
        }
      }
    }

    function showMatches(matches) {
      hideMatches();
      for (const match of matches) {
        matchesById.set(String(match.id), match);
        const $label = $("<div></div>").text(match.text);
        if (match.aliases) {
          $label.append(
            $('<div class="small text-body-secondary"></div>').text(
              `Also known as ${match.aliases}`
            )
          );
        }
        const $use = $(
          '<button type="button" class="btn btn-sm btn-outline-primary text-nowrap">Use this person</button>'
        ).attr("data-person-id", match.id);
        $matchList.append(
          $(
            '<li class="list-group-item d-flex justify-content-between align-items-center gap-2"></li>'
          )
            .append($label)
            .append($use)
        );
      }
      $matches.removeClass("d-none");
      $anyway.removeClass("d-none");
      $submit.addClass("d-none");
    }

    function finish(option) {
      result = option;
      modal.hide();
    }

    function submit(confirm) {
      if (busy) return;
      busy = true;
      $buttons.prop("disabled", true);
      clearErrors();
      fetchJSON(url, {
        data: {
          first_name: $first.val(),
          last_name: $last.val(),
          confirm: confirm ? "true" : "",
        },
      })
        .then((response) => {
          if (response.status === 201) {
            finish(response.data);
          } else if (response.status === 409 && response.data) {
            showMatches(response.data.matches);
          } else if (response.data && response.data.errors) {
            showErrors(response.data.errors);
          }
        })
        .catch(() => {})
        .finally(() => {
          busy = false;
          $buttons.prop("disabled", false);
        });
    }

    const [first = "", ...rest] = input.trim().split(/\s+/);
    $first.val(first);
    $last.val(rest.join(" "));
    clearErrors();
    hideMatches();

    $form.on("submit.picker", (event) => {
      event.preventDefault();
      // While matches are shown, require an explicit choice.
      if ($anyway.hasClass("d-none")) submit(false);
    });
    $anyway.on("click.picker", () => submit(true));
    $matchList.on("click.picker", "[data-person-id]", function () {
      finish(matchesById.get(this.getAttribute("data-person-id")));
    });
    // Matches apply to the names that were checked; recheck after edits.
    $inputs.on("input.picker", hideMatches);

    // Bootstrap's dotted event names clash with Cash namespaces, so use the DOM API.
    modalEl.addEventListener("shown.bs.modal", () => $first[0].focus(), { once: true });
    modalEl.addEventListener(
      "hidden.bs.modal",
      () => {
        $form.off("submit.picker");
        $anyway.off("click.picker");
        $matchList.off("click.picker");
        $inputs.off("input.picker");
        done(result);
      },
      { once: true }
    );
    modal.show();
  }

  /** Add an option to every picker that uses the same search endpoint. */
  function shareOption(searchUrl, option) {
    document.querySelectorAll("select[data-picker]").forEach((select) => {
      if (select.tomselect && select.dataset.searchUrl === searchUrl) {
        select.tomselect.addOption(option);
      }
    });
  }

  function initPicker(select) {
    if (select.tomselect) return select.tomselect;
    const { searchUrl, createUrl, createKind } = select.dataset;
    const createRecord = createKind === "person" ? createPerson : createNamed;

    return new TomSelect(select, {
      valueField: "id",
      labelField: "text",
      searchField: ["text", "aliases"],
      preload: "focus",
      plugins: select.multiple ? ["remove_button"] : ["clear_button"],
      render,
      load(query, callback) {
        fetchJSON(searchUrl, { method: "GET", data: { q: query } })
          .then((response) => callback(response.ok ? response.data.results : []))
          .catch(() => callback([]));
      },
      create: createUrl
        ? (input, callback) => {
            let called = false;
            createRecord(createUrl, input, (option) => {
              if (called) return;
              called = true;
              if (option) {
                shareOption(searchUrl, option);
              }
              callback(option || undefined);
            });
          }
        : false,
    });
  }

  function initPickers(root = document) {
    return Array.from(root.querySelectorAll("select[data-picker]"), initPicker);
  }

  window.initPicker = initPicker;
  window.initPickers = initPickers;
})();
