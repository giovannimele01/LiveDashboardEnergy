import { useEffect, useState } from "react";

/**
 * Chart colors (SVG attributes cannot read CSS variables). Series colors follow the entity on
 * every chart: actual load, model forecast, benchmark. Validated for colorblind separation
 * on the light and dark card surfaces; the legend and the table view carry identity too.
 */
export interface ChartTheme {
  actual: string;
  forecast: string;
  naive: string;
  grid: string;
  axis: string;
  text: string;
  surface: string;
  alarm: string;
  reference: string;
  drift: Record<string, string>;
}

const LIGHT: ChartTheme = {
  actual: "#257de0",
  forecast: "#f47230",
  naive: "#00b894",
  grid: "#e7e7e7",
  axis: "#5f6672",
  text: "#1a1d23",
  surface: "#ffffff",
  alarm: "#dc3c3d",
  reference: "#5f6672",
  drift: { concept: "#6a4ce2", covariate: "#ee7fac", forecast: "#f2a600", supply: "#008a17" },
};

const DARK: ChartTheme = {
  actual: "#338ced",
  forecast: "#e76624",
  naive: "#00a888",
  grid: "#303030",
  axis: "#9aa1ad",
  text: "#e8eaee",
  surface: "#1a1d24",
  alarm: "#dc3c3d",
  reference: "#9aa1ad",
  drift: { concept: "#9887ef", covariate: "#e24d8b", forecast: "#d28e05", supply: "#0aac23" },
};

const QUERY = "(prefers-color-scheme: dark)";

export function useChartTheme(): ChartTheme {
  const [dark, setDark] = useState(() => window.matchMedia?.(QUERY).matches ?? false);
  useEffect(() => {
    const media = window.matchMedia?.(QUERY);
    if (!media) return;
    const onChange = () => setDark(media.matches);
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);
  return dark ? DARK : LIGHT;
}
