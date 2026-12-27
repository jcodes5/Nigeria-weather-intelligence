"use client";

import { gridCellValue } from "@/lib/colormap";
import { formatLayerValue } from "@/lib/format";
import { MAJOR_CITIES } from "@/lib/majorCities";
import type { GridMeta, LayerMeta } from "@/lib/types";

export interface GridFieldLike {
  grid: GridMeta;
  nx: number;
  ny: number;
  values: (number | null)[];
}

export interface ModelFieldColumn {
  key: string;
  label: string;
  field: GridFieldLike | null;
}

export function MajorCitiesTable({
  layer,
  columns,
  caption,
  defaultOpen = false,
}: {
  layer: LayerMeta;
  columns: ModelFieldColumn[];
  caption: string;
  defaultOpen?: boolean;
}) {
  return (
    <details className="data-details" open={defaultOpen || undefined}>
      <summary>Values at major cities — accessible table alternative</summary>
      <p className="data-details__note">
        Nearest model grid point to each city (not bilinearly interpolated). Values are shown in the
        layer display unit ({layer.display.unit}); “No data” means the model value is missing.
      </p>
      <div className="table-wrap" role="region" aria-label={caption} tabIndex={0}>
        <table className="data-table">
          <caption>{caption}</caption>
          <thead>
            <tr>
              <th scope="col">City</th>
              <th scope="col">State</th>
              {columns.map((c) => (
                <th scope="col" key={c.key}>
                  {c.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {MAJOR_CITIES.map((city) => (
              <tr key={city.name}>
                <th scope="row">{city.name}</th>
                <td>{city.state}</td>
                {columns.map((c) => {
                  const value = c.field ? gridCellValue(c.field, city.lat, city.lon) : null;
                  return (
                    <td key={c.key} className={value === null ? "is-missing" : undefined}>
                      {formatLayerValue(layer, value)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}
