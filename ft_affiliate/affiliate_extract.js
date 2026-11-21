(() => {
  const isVisible = (element) => {
    if (!element || !element.getClientRects().length) return false;
    for (let node = element; node && node !== document.documentElement; node = node.parentElement) {
      const style = window.getComputedStyle(node);
      if (
        style.visibility === "hidden" ||
        style.display === "none" ||
        style.opacity === "0"
      ) {
        return false;
      }
    }
    return true;
  };
  const text = (element) => (element.innerText || "").replace(/\s+/g, " ").trim();
  const headerKey = (value) => value.toLowerCase().replace(/[^a-z0-9]/g, "");
  const required = [
    ["customerid", "clientid", "customernumber"],
    ["commissiontype", "type"],
    ["amount", "commissionamount", "commissionearned", "commissionvalue"],
    ["purchaseprice", "saleprice", "orderprice", "price"],
    ["product", "productname", "item"],
    ["date", "commissiondate", "createdat", "transactiondate", "datetime"],
  ];

  const candidates = Array.from(document.querySelectorAll("table"))
    .filter(isVisible)
    .map((table) => {
      const headerRow = table.querySelector("thead tr") || table.querySelector("tr");
      if (!headerRow || !isVisible(headerRow)) return null;
      const headers = Array.from(headerRow.querySelectorAll("th, td"))
        .filter(isVisible)
        .map(text);
      const normalized = headers.map(headerKey);
      const score = required.reduce(
        (count, aliases) => count + (normalized.some((item) => aliases.includes(item)) ? 1 : 0),
        0,
      );
      return { table, headers, headerRow, score };
    })
    .filter(Boolean)
    .sort((left, right) => right.score - left.score);
  const commissionTable = candidates.find((candidate) => candidate.score === required.length);
  if (!commissionTable) {
    return { error: "visible_commission_table_not_recognized" };
  }

  const bodyRows = Array.from(commissionTable.table.querySelectorAll("tbody tr"))
    .filter((row) => row !== commissionTable.headerRow && isVisible(row))
    .map((row) => {
      const cells = Array.from(row.querySelectorAll("th, td")).filter(isVisible);
      return cells.map(text);
    })
    .filter((row) => row.some(Boolean));

  const statValues = {};
  const allowedStatLabel = /(wallet|balance|referral|commission|earned|pending|paid)/i;
  for (const label of Array.from(document.querySelectorAll("dt")).filter(isVisible)) {
    const key = text(label);
    const valueElement = label.nextElementSibling;
    const value = valueElement && isVisible(valueElement) ? text(valueElement) : "";
    if (key && value && allowedStatLabel.test(key) && /\d/.test(value) && !value.includes("@")) {
      statValues[key] = value;
    }
  }
  for (const label of Array.from(document.querySelectorAll("[data-stat-label]")).filter(isVisible)) {
    const key = label.getAttribute("data-stat-label") || "";
    const valueElement = label.parentElement?.querySelector("[data-stat-value]");
    const value = valueElement && isVisible(valueElement) ? text(valueElement) : "";
    if (
      key &&
      allowedStatLabel.test(key) &&
      value &&
      /\d/.test(value) &&
      !value.includes("@")
    ) {
      statValues[key] = value;
    }
  }

  const wallet = {};
  const referrals = {};
  for (const [key, value] of Object.entries(statValues)) {
    if (/wallet|balance|commission|earned|pending|paid/i.test(key)) wallet[key] = value;
    if (/referral/i.test(key)) referrals[key] = value;
  }

  const pageParams = new Set([
    "page",
    "pagenumber",
    "page_number",
    "pageindex",
    "page_index",
    "offset",
    "limit",
  ]);
  const paginationLinks = Array.from(document.querySelectorAll("a"))
    .filter(isVisible)
    .filter((link) => link.getAttribute("aria-disabled") !== "true")
    .map((link) => {
      try {
        return { link, url: new URL(link.href, location.href) };
      } catch {
        return null;
      }
    })
    .filter(Boolean)
    .filter(({ url }) => {
      const keys = Array.from(url.searchParams.keys()).map((key) => key.toLowerCase());
      return (
        url.origin === location.origin &&
        url.pathname === location.pathname &&
        keys.length > 0 &&
        keys.every((key) => pageParams.has(key))
      );
    });
  const explicitNext = paginationLinks.find(({ link }) => {
    const label = `${link.getAttribute("aria-label") || ""} ${text(link)}`.toLowerCase();
    return link.rel === "next" || /\bnext\b/.test(label);
  });
  let nextUrl = explicitNext ? explicitNext.url.href : null;
  if (!nextUrl) {
    const pageKeys = ["page", "pagenumber", "page_number", "pageindex", "page_index"];
    const currentUrl = new URL(location.href);
    const queryValue = (url, key) =>
      Array.from(url.searchParams.entries()).find(([name]) => name.toLowerCase() === key)?.[1];
    const currentPageKey = pageKeys.find((key) => queryValue(currentUrl, key) !== undefined);
    const linkPageKey = pageKeys.find((key) =>
      paginationLinks.some(({ url }) => queryValue(url, key) !== undefined),
    );
    const hasCurrentOffset = queryValue(currentUrl, "offset") !== undefined;
    const hasLinkOffset = paginationLinks.some(({ url }) => queryValue(url, "offset") !== undefined);
    const key = currentPageKey || linkPageKey || (hasCurrentOffset || hasLinkOffset ? "offset" : null);
    if (key) {
      const currentValue = Number(
        queryValue(currentUrl, key) || (key === "offset" ? "0" : "1"),
      );
      const following = paginationLinks
        .map(({ url }) => ({ url, value: Number(queryValue(url, key)) }))
        .filter(({ value }) => Number.isFinite(value) && value > currentValue)
        .sort((left, right) => left.value - right.value);
      if (following.length) nextUrl = following[0].url.href;
    }
  }
  const paginationButtons = Array.from(document.querySelectorAll("button"))
    .filter(isVisible)
    .filter((button) => {
      const label = `${button.getAttribute("aria-label") || ""} ${text(button)}`.toLowerCase();
      return (
        !button.disabled &&
        button.getAttribute("aria-disabled") !== "true" &&
        /\bnext\b/.test(label)
      );
    });
  const visibleNextLinks = Array.from(document.querySelectorAll("a"))
    .filter(isVisible)
    .filter((link) => link.getAttribute("aria-disabled") !== "true")
    .filter((link) => {
      const label = `${link.getAttribute("aria-label") || ""} ${text(link)}`.toLowerCase();
      return link.rel === "next" || /\bnext\b/.test(label);
    });
  const recognizedPaginationElements = new Set(paginationLinks.map(({ link }) => link));
  return {
    headers: commissionTable.headers,
    rows: bodyRows,
    wallet,
    referrals,
    next_url: nextUrl,
    unsupported_next_button:
      (paginationButtons.length > 0 && !nextUrl) ||
      visibleNextLinks.some((link) => !recognizedPaginationElements.has(link)),
  };
})()
