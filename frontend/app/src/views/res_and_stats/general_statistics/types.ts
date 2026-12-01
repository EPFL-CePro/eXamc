/** Grades distribution, one line per scale, exam or section. */
export interface GradesLineChart {
    canvasId: string;
    /** Title of the y axis: "Count", or "% normalized" when lines are shares of their students. */
    yLabel: string;
    datasets: { label: string; data: number[] }[];
}

/** Average grade of the global, common and individual parts, per exam or per section (bar chart). */
export interface ComVsIndChart {
    canvasId: string;
    /** The exams' codes or the sections. */
    labels: string[];
    global: number[];
    common: number[];
    individual: number[];
}

/** Each student's common points against their individual points (scatter plot). */
export interface CorrelationChart {
    canvasId: string;
    points: { x: number; y: number }[];
}

/** Data of every chart of the page (general-stats-charts json_script). */
export interface GeneralStatsCharts {
    /** The grades, the x axis of every grades distribution. */
    grades: (number | string)[];
    lines: GradesLineChart[];
    comVsInd: ComVsIndChart[];
    correlation: CorrelationChart[];
}
