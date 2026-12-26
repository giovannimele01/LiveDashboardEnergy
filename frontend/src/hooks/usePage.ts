import { useEffect, useState } from "react";

import { pageFromHash, type Page } from "../forecastData";

/** The page shown, from the URL hash: a reload keeps it, the back button works. */
export function usePage(): Page {
  const [page, setPage] = useState(() => pageFromHash(window.location.hash));
  useEffect(() => {
    const onChange = () => setPage(pageFromHash(window.location.hash));
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return page;
}
