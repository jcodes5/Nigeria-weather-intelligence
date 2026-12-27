"use client";

import { useEffect, useRef } from "react";
import type { EChartsOption, EChartsType } from "echarts";

export function Chart({
  option,
  height = 280,
  ariaLabel,
}: {
  option: EChartsOption;
  height?: number;
  ariaLabel: string;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<EChartsType | null>(null);
  const optionRef = useRef<EChartsOption>(option);
  optionRef.current = option;

  useEffect(() => {
    let disposed = false;
    let observer: ResizeObserver | null = null;
    import("echarts")
      .then((echarts) => {
        if (disposed || !containerRef.current) return;
        const chart = echarts.init(containerRef.current, undefined, { renderer: "canvas" });
        chartRef.current = chart;
        chart.setOption(optionRef.current, { notMerge: true });
        observer = new ResizeObserver(() => {
          if (!disposed) chart.resize();
        });
        observer.observe(containerRef.current);
      })
      .catch(() => {
        // Chart library failed to load; the data table alternative remains available.
      });
    return () => {
      disposed = true;
      observer?.disconnect();
      chartRef.current?.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    if (chart) chart.setOption(option, { notMerge: true });
  }, [option]);

  return <div ref={containerRef} className="chart" style={{ height }} role="img" aria-label={ariaLabel} />;
}
