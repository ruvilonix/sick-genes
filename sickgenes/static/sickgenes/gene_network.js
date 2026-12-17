/*
 * The gene network page: fetches the genes and STRING interactions for the
 * filters in the page's URL and draws them with sigma.js.
 *
 * Libraries (vendored in vendor/, MIT licensed): graphology (the graph),
 * graphology-library (ForceAtlas2 layout), sigma (WebGL drawing, zoom, drag).
 */
(function () {
    'use strict';

    const COLORS = {
        node: '#2c6d9b',          // --sg-brand
        nodeSelected: '#183f5e',  // --sg-link-hover
        faded: '#d5dce2',
        edge: '#c3ccd4',
        edgeFocus: '#5d7f99',
        edgeAmongPartners: '#b3c0cb',
        label: '#1e2328',         // body text
    };

    const container = document.getElementById('network-graph');
    const statusBox = document.getElementById('network-status');
    const summary = document.getElementById('network-summary');
    const details = document.getElementById('network-details');
    const defaultDetails = details.cloneNode(true);
    const legend = document.getElementById('network-legend');
    const search = document.getElementById('network-search');
    const symbolList = document.getElementById('network-gene-symbols');
    const showUnconnected = document.getElementById('network-show-unconnected');

    let data = null;       // {genes, interactions} from the server
    let graph = null;
    let renderer = null;
    let layoutFrame = null;
    let hovered = null;
    let selected = container.dataset.selected || null;

    // Circle area grows with the number of studies, so a gene found in four
    // studies has four times the ink of a gene found in one
    function nodeSize(studies) {
        return 4 * Math.sqrt(studies);
    }

    function geneUrl(symbol) {
        return container.dataset.geneUrl.replace('GENE', encodeURIComponent(symbol));
    }

    function setStatus(text) {
        statusBox.textContent = text;
        statusBox.hidden = !text;
    }

    function plural(count, one, many) {
        return `${count.toLocaleString()} ${count === 1 ? one : many}`;
    }

    // A small seeded random generator, so the same data lays out the same way on every visit
    function seededRandom(seed) {
        return function () {
            seed |= 0;
            seed = (seed + 0x6d2b79f5) | 0;
            let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
            t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
            return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
        };
    }

    function buildGraph() {
        const built = new graphology.Graph({ type: 'undirected' });
        const degree = new Array(data.genes.length).fill(0);
        data.interactions.forEach(([a, b]) => { degree[a]++; degree[b]++; });

        const random = seededRandom(data.genes.length * 7919 + data.interactions.length);
        data.genes.forEach(([symbol, name, studies], index) => {
            if (!degree[index] && !showUnconnected.checked) return;
            const angle = random() * 2 * Math.PI;
            const radius = Math.sqrt(random()) * 100;
            built.addNode(symbol, {
                label: symbol,
                name: name,
                studies: studies,
                x: Math.cos(angle) * radius,
                y: Math.sin(angle) * radius,
                size: nodeSize(studies),
                color: COLORS.node,
            });
        });
        data.interactions.forEach(([a, b, score]) => {
            built.addEdge(data.genes[a][0], data.genes[b][0], {
                score: score,
                // Thicker for more confident interactions
                size: 0.5 + 1.5 * (score - 400) / 600,
                color: COLORS.edge,
                // Stronger interactions pull genes closer together in the layout
                weight: score / 1000,
            });
        });
        return built;
    }

    // ForceAtlas2 in short bursts, so the page stays responsive and the
    // network visibly settles into shape
    function runLayout(onDone) {
        const fa2 = graphologyLibrary.layoutForceAtlas2;
        // ForceAtlas2's own settings for a graph of this size, which in testing
        // settled within a few hundred iterations
        const settings = Object.assign(fa2.inferSettings(graph), { barnesHutOptimize: graph.order > 300 });
        const totalIterations = graph.order > 1000 ? 200 : 400;
        let done = 0;
        function step() {
            const started = performance.now();
            while (done < totalIterations && performance.now() - started < 14) {
                fa2.assign(graph, { iterations: 10, settings: settings, getEdgeWeight: 'weight' });
                done += 10;
            }
            if (done < totalIterations) {
                layoutFrame = requestAnimationFrame(step);
            } else {
                layoutFrame = null;
                // Nudge apart genes that still overlap
                graphologyLibrary.layoutNoverlap.assign(graph, { maxIterations: 50, settings: { ratio: 1.2, margin: 1 } });
                onDone();
            }
        }
        layoutFrame = requestAnimationFrame(step);
    }

    function focusedNodes() {
        const focus = hovered || selected;
        if (!focus || !graph.hasNode(focus)) return null;
        const nodes = new Set(graph.neighbors(focus));
        nodes.add(focus);
        return { focus: focus, nodes: nodes };
    }

    function nodeReducer(node, display) {
        const result = {};
        const focused = focusedNodes();
        if (node === selected) {
            result.color = COLORS.nodeSelected;
            result.highlighted = true;
            result.labelVisibility = 'visible';
            result.zIndex = 2;
        }
        if (focused) {
            if (focused.nodes.has(node)) {
                // Label every partner of a gene with few; for hubs, labels that
                // would overlap are left out until you zoom in
                if (focused.nodes.size <= 31) result.labelVisibility = 'visible';
                result.zIndex = result.zIndex || 1;
            } else {
                result.color = COLORS.faded;
                result.labelVisibility = 'hidden';
                result.zIndex = 0;
            }
        }
        return result;
    }

    function edgeReducer(edge, display) {
        const focused = focusedNodes();
        if (!focused) return {};
        const [source, target] = graph.extremities(edge);
        if (source === focused.focus || target === focused.focus) {
            return { color: COLORS.edgeFocus, zIndex: 2 };
        }
        // Keep the interactions among the partners themselves, so the
        // neighbourhood's own structure shows, not just a star
        if (focused.nodes.has(source) && focused.nodes.has(target)) {
            return { color: COLORS.edgeAmongPartners, zIndex: 1 };
        }
        return { visibility: 'hidden' };
    }

    function refresh() {
        if (renderer) renderer.refresh({ skipIndexation: true });
    }

    function showDetails(symbol) {
        details.replaceChildren();
        if (!symbol || !graph.hasNode(symbol)) {
            details.append(...defaultDetails.cloneNode(true).childNodes);
            return;
        }
        const attributes = graph.getNodeAttributes(symbol);

        const heading = document.createElement('h2');
        heading.className = 'network-gene-symbol';
        const link = document.createElement('a');
        link.href = geneUrl(symbol);
        link.textContent = symbol;
        heading.append(link);

        const name = document.createElement('p');
        name.className = 'text-secondary mb-2';
        name.textContent = attributes.name;

        const counts = document.createElement('p');
        counts.className = 'mb-2';
        const partners = graph.neighbors(symbol)
            .map((other) => ({ symbol: other, score: graph.getEdgeAttribute(symbol, other, 'score') }))
            .sort((a, b) => b.score - a.score || a.symbol.localeCompare(b.symbol));
        counts.textContent = `Found in ${plural(attributes.studies, 'study', 'studies')}; `
            + `${plural(partners.length, 'interaction partner', 'interaction partners')} shown.`;

        details.append(heading, name, counts);

        if (partners.length) {
            const list = document.createElement('ol');
            list.className = 'network-partners list-unstyled small mb-0';
            partners.forEach((partner) => {
                const item = document.createElement('li');
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'btn btn-link btn-sm p-0 align-baseline';
                button.textContent = partner.symbol;
                button.addEventListener('click', () => select(partner.symbol, true));
                const score = document.createElement('span');
                score.className = 'text-secondary';
                score.textContent = ` ${(partner.score / 1000).toFixed(3)} · `
                    + plural(graph.getNodeAttribute(partner.symbol, 'studies'), 'study', 'studies');
                item.append(button, score);
                list.append(item);
            });
            const caption = document.createElement('p');
            caption.className = 'small text-secondary mb-1';
            caption.textContent = 'Partners, by STRING score:';
            details.append(caption, list);
        }
    }

    function moveCameraTo(symbol) {
        const position = renderer.getNodeDisplayData(symbol);
        if (position) {
            renderer.getCamera().animate({ x: position.x, y: position.y, ratio: 0.6 }, { duration: 500 });
        }
    }

    function select(symbol, moveCamera) {
        selected = symbol && graph.hasNode(symbol) ? symbol : null;
        showDetails(selected);
        refresh();
        if (selected && moveCamera) moveCameraTo(selected);

        // Keep the selected gene in the URL, so the view can be linked to
        const url = new URL(window.location.href);
        if (selected) url.searchParams.set('gene', selected); else url.searchParams.delete('gene');
        window.history.replaceState(null, '', url);
    }

    function drawLegend() {
        legend.replaceChildren();
        const most = data.genes.reduce((max, gene) => Math.max(max, gene[2]), 1);
        const steps = [1, 2, 5, 10, 20, 50].filter((n) => n <= most);
        if (steps[steps.length - 1] !== most) steps.push(most);
        steps.slice(-4).forEach((studies) => {
            const item = document.createElement('div');
            item.className = 'network-legend-item';
            const dot = document.createElement('span');
            dot.className = 'network-legend-dot';
            // Sizes as drawn at the current zoom
            const diameter = 2 * (renderer ? renderer.scaleSize(nodeSize(studies)) : nodeSize(studies));
            dot.style.width = dot.style.height = `${diameter}px`;
            const text = document.createElement('span');
            text.textContent = studies;
            item.append(dot, text);
            legend.append(item);
        });
    }

    function draw() {
        if (layoutFrame) cancelAnimationFrame(layoutFrame);
        if (renderer) renderer.kill();
        renderer = null;
        hovered = null;

        graph = buildGraph();
        const hiddenCount = data.genes.length - graph.order;
        summary.textContent = `${plural(graph.order, 'gene', 'genes')}, `
            + `${plural(graph.size, 'interaction', 'interactions')}`
            + (hiddenCount ? ` (${plural(hiddenCount, 'gene', 'genes')} with no interactions hidden)` : '');

        symbolList.replaceChildren(...graph.nodes().sort().map((symbol) => {
            const option = document.createElement('option');
            option.value = symbol;
            return option;
        }));
        search.disabled = graph.order === 0;

        if (graph.order === 0) {
            setStatus(data.genes.length
                ? 'None of these genes have interactions at this confidence. Try a lower confidence, or show genes with no interactions.'
                : 'No genes match these filters.');
            showDetails(null);
            return;
        }

        setStatus('Arranging the network…');
        renderer = new Sigma(graph, container, {
            settings: {
                // Node sizes in pixels, growing a little as you zoom in
                itemSizesReference: 'screen',
                enableNodeDrag: true,
                labelColor: { color: COLORS.label },
                labelFont: '"Source Sans 3", system-ui, sans-serif',
                labelSize: 13,
                labelRenderedSizeThreshold: 6,
                labelDensity: 0.6,
                hideEdgesOnMove: graph.size > 20000,
                minCameraRatio: 0.02,
                maxCameraRatio: 4,
                zIndex: true,
            },
            nodeReducer: nodeReducer,
            edgeReducer: edgeReducer,
        });

        renderer.getCamera().on('updated', drawLegend);
        drawLegend();

        renderer.on('enterNode', ({ node }) => { hovered = node; container.style.cursor = 'pointer'; refresh(); });
        renderer.on('leaveNode', () => { hovered = null; container.style.cursor = ''; refresh(); });
        renderer.on('clickNode', ({ node }) => select(node === selected ? null : node, false));
        renderer.on('clickStage', () => select(null, false));
        renderer.on('doubleClickNode', ({ node, preventSigmaDefault }) => {
            preventSigmaDefault();
            window.location.href = geneUrl(node);
        });

        runLayout(() => {
            setStatus('');
            if (selected && graph.hasNode(selected)) {
                select(selected, true);
            } else {
                select(null, false);
            }
        });
    }

    function findGene(text) {
        const wanted = text.trim().toUpperCase();
        if (!wanted || !graph) return null;
        return graph.nodes().find((symbol) => symbol.toUpperCase() === wanted) || null;
    }

    search.addEventListener('change', () => {
        const symbol = findGene(search.value);
        if (symbol) {
            select(symbol, true);
            search.value = '';
            search.classList.remove('is-invalid');
        } else if (search.value.trim()) {
            search.classList.add('is-invalid');
        }
    });
    search.addEventListener('input', () => search.classList.remove('is-invalid'));
    // The search box sits in the filter form: Enter finds the gene instead of submitting it
    search.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
            event.preventDefault();
            search.dispatchEvent(new Event('change'));
        }
    });

    showUnconnected.addEventListener('change', draw);

    // Changing a filter reloads the page with it, so the URL always matches the view
    document.querySelectorAll('#network-filters select, #network-filters input[type=number]').forEach((field) => {
        field.addEventListener('change', () => field.form.requestSubmit());
    });

    document.getElementById('network-zoom-in').addEventListener('click', () => {
        if (renderer) renderer.getCamera().animatedZoom({ duration: 300 });
    });
    document.getElementById('network-zoom-out').addEventListener('click', () => {
        if (renderer) renderer.getCamera().animatedUnzoom({ duration: 300 });
    });
    document.getElementById('network-zoom-reset').addEventListener('click', () => {
        if (renderer) renderer.getCamera().animatedReset({ duration: 300 });
    });

    fetch(container.dataset.url + window.location.search, { headers: { Accept: 'application/json' } })
        .then((response) => {
            if (!response.ok) throw new Error(`The server answered ${response.status}`);
            return response.json();
        })
        .then((json) => {
            data = json;
            draw();
        })
        .catch((error) => {
            setStatus('The network could not be loaded. Please try again later.');
            console.error(error);
        });
})();
