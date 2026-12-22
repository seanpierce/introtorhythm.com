(() => {
    "use strict";

    const dashboard = document.getElementById("sysmon-dashboard");

    if (!dashboard) return;

    const endpoint = dashboard.dataset.metricsUrl;
    const interval = 5000;
    const historyDuration = 5 * 60 * 1000;

    const history = [];

    const canvas = document.getElementById("sm-chart");
    const ctx = canvas.getContext("2d");

    let timer = null;
    let fetching = false;

    const byId = (id) => document.getElementById(id);

    // Format uptime into days, hours and minutes.

    function formatUptime(seconds) {
        const days = Math.floor(seconds / 86400);
        const hours = Math.floor((seconds % 86400) / 3600);
        const minutes = Math.floor((seconds % 3600) / 60);

        return days > 0
            ? `${days}d ${hours}h ${minutes}m`
            : `${hours}h ${minutes}m`;
    }

    function setStatus(message, state) {
        const status = byId("sm-status");

        status.textContent = message;
        status.dataset.state = state;
    }

    // Update metric cards.

    function updateMetrics(data) {
        const metrics = {
            cpu: data.cpu_usage,
            ram: data.ram_usage,
            disk: data.disk_usage,
        };

        for (const [name, value] of Object.entries(metrics)) {
            byId(`sm-${name}`).textContent = `${value.toFixed(1)}%`;
            byId(`sm-${name}-bar`).value = value;
        }

        byId("sm-uptime").textContent =
            formatUptime(data.uptime_seconds);

        byId("sm-updated").textContent =
            `Updated ${new Date(data.timestamp).toLocaleTimeString()}`;
    }

    // Maintain a rolling five-minute history.

    function recordMetrics(data) {
        history.push({
            timestamp: Date.now(),
            cpu: data.cpu_usage,
            ram: data.ram_usage,
        });

        pruneHistory();
    }

    function pruneHistory() {
        const cutoff = Date.now() - historyDuration;

        while (history.length && history[0].timestamp < cutoff) {
            history.shift();
        }
    }

    // Draw performance graph.

    function drawChart() {
        if (!ctx) return;

        pruneHistory();

        const styles = getComputedStyle(dashboard);
        const color = (name) =>
            styles.getPropertyValue(name).trim();

        const width = canvas.clientWidth;
        const height = canvas.clientHeight;

        if (!width || !height) return;

        const dpr = window.devicePixelRatio || 1;

        canvas.width = Math.round(width * dpr);
        canvas.height = Math.round(height * dpr);

        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, width, height);

        const padding = {
            top: 12,
            right: 16,
            bottom: 28,
            left: 42,
        };

        const chartWidth = width - padding.left - padding.right;
        const chartHeight = height - padding.top - padding.bottom;

        if (chartWidth <= 0 || chartHeight <= 0) return;

        const now = Date.now();
        const start = now - historyDuration;

        const x = (timestamp) =>
            padding.left +
            ((timestamp - start) / historyDuration) * chartWidth;

        const y = (value) =>
            padding.top +
            chartHeight * (1 - value / 100);

        // Horizontal grid lines.

        ctx.font = "11px sans-serif";
        ctx.textAlign = "right";
        ctx.textBaseline = "middle";

        for (let value = 0; value <= 100; value += 25) {
            ctx.beginPath();
            ctx.strokeStyle = color("--sm-border");
            ctx.lineWidth = 1;

            ctx.moveTo(padding.left, y(value));
            ctx.lineTo(width - padding.right, y(value));
            ctx.stroke();

            ctx.fillStyle = color("--sm-muted");
            ctx.fillText(`${value}%`, padding.left - 8, y(value));
        }

        // Time axis.

        ctx.textBaseline = "top";

        const divisions = chartWidth < 300 ? 2 : 5;

        for (let i = 0; i <= divisions; i++) {
            const position =
                padding.left + (i / divisions) * chartWidth;

            const minutes = 5 - (i / divisions) * 5;

            const label = i === divisions
                ? "Now"
                : `-${Number(minutes.toFixed(1))}m`;

            ctx.textAlign = i === 0
                ? "left"
                : i === divisions
                    ? "right"
                    : "center";

            ctx.fillText(
                label,
                position,
                height - padding.bottom + 10
            );
        }

        // Keep the graph within the plotting area.

        ctx.save();

        ctx.beginPath();
        ctx.rect(
            padding.left,
            padding.top,
            chartWidth,
            chartHeight
        );
        ctx.clip();

        function drawSeries(key, seriesColor) {
            if (!history.length) return;

            ctx.beginPath();
            ctx.strokeStyle = seriesColor;
            ctx.lineWidth = 2;
            ctx.lineJoin = "round";
            ctx.lineCap = "round";

            history.forEach((point, index) => {
                const previous = history[index - 1];

                // Avoid connecting across missing samples.

                if (!previous ||
                    point.timestamp - previous.timestamp > 15000) {
                    ctx.moveTo(x(point.timestamp), y(point[key]));
                } else {
                    ctx.lineTo(x(point.timestamp), y(point[key]));
                }
            });

            ctx.stroke();

            const latest = history[history.length - 1];

            ctx.beginPath();
            ctx.fillStyle = seriesColor;
            ctx.arc(x(latest.timestamp), y(latest[key]), 3, 0, Math.PI * 2);
            ctx.fill();
        }

        drawSeries("ram", color("--sm-ram"));
        drawSeries("cpu", color("--sm-accent"));

        ctx.restore();
    }

    // Retrieve metrics from Django.

    async function fetchMetrics() {
        if (document.hidden || fetching) return;

        fetching = true;

        const controller = new AbortController();

        const timeout = setTimeout(
            () => controller.abort(),
            10000
        );

        try {
            const response = await fetch(endpoint, {
                credentials: "same-origin",
                cache: "no-store",
                signal: controller.signal,
                headers: {
                    Accept: "application/json",
                },
            });

            if (!response.ok) {
                throw new Error(`HTTP ${response.status}`);
            }

            const data = await response.json();

            const percentages = [
                data.cpu_usage,
                data.ram_usage,
                data.disk_usage,
            ];

            if (
                !percentages.every(value =>
                    Number.isFinite(value) &&
                    value >= 0 &&
                    value <= 100
                ) ||
                !Number.isFinite(data.uptime_seconds) ||
                data.uptime_seconds < 0 ||
                Number.isNaN(Date.parse(data.timestamp))
            ) {
                throw new Error("Invalid metrics response");
            }

            updateMetrics(data);
            recordMetrics(data);
            drawChart();

            setStatus("● Connected", "online");

        } catch (error) {
            console.warn("SysMon:", error);

            setStatus("● Disconnected", "offline");
            drawChart();

        } finally {
            clearTimeout(timeout);
            fetching = false;

            if (!document.hidden) {
                clearTimeout(timer);
                timer = setTimeout(fetchMetrics, interval);
            }
        }
    }

    // Pause monitoring when the page is hidden.

    document.addEventListener("visibilitychange", () => {
        clearTimeout(timer);

        if (!document.hidden) {
            drawChart();
            fetchMetrics();
        }
    });

    // Redraw when the graph is resized.

    const resizeObserver = new ResizeObserver(drawChart);
    resizeObserver.observe(canvas);

    // Redraw when Unfold switches themes.

    const themeObserver = new MutationObserver(drawChart);

    themeObserver.observe(document.documentElement, {
        attributes: true,
        attributeFilter: ["class"],
    });

    // Initialize dashboard.

    drawChart();
    fetchMetrics();

})();