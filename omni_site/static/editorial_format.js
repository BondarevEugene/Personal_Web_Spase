/* Author-only toolbar. It inserts a tiny safe text vocabulary, not HTML. */
document.querySelectorAll("[data-editorial-format]").forEach(function (toolbar) {
  toolbar.addEventListener("click", function (event) {
    var button = event.target.closest("button[data-format]");
    var area = toolbar.parentElement.querySelector("textarea");
    if (!button || !area) return;
    var start = area.selectionStart;
    var end = area.selectionEnd;
    var selected = area.value.slice(start, end) || "текст";
    var formats = {
      bold: "**" + selected + "**",
      italic: "*" + selected + "*",
      list: selected.split("\n").map(function (item) { return "- " + item; }).join("\n"),
      numbered: selected.split("\n").map(function (item, index) { return (index + 1) + ". " + item; }).join("\n"),
      quote: selected.split("\n").map(function (item) { return "> " + item; }).join("\n"),
      link: "[" + selected.replace(/[\[\]]/g, "") + "](https://)"
    };
    if (!Object.prototype.hasOwnProperty.call(formats, button.dataset.format)) return;
    area.setRangeText(formats[button.dataset.format], start, end, "select");
    area.focus();
  });
});
