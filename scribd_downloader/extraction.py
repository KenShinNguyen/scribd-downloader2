"""Collect positioned text and images from rendered pages."""

from selenium.common.exceptions import WebDriverException


def extract_page_content(driver, page_numbers):
    """
    Read the text runs and images of loaded Scribd pages from the live HTML.

    Scribd renders each page as HTML: absolutely positioned text spans that
    carry the uploaded document's fonts, sizes and colours, plus <img> tags
    for figures. Every position and size is returned in the same CSS pixel
    space as the rendered .outer_page box (the one the PDF export prints), so
    1px == 0.75pt.
    """
    # Print emulation hides every page except the one being printed, which
    # would make all measurements zero. Measure in normal screen media.
    try:
        driver.execute_cdp_cmd("Emulation.setEmulatedMedia", {"media": ""})
    except WebDriverException:
        pass

    return driver.execute_script(
        """
        const pageNumbers = arguments[0];
        const scaleCache = new Map();

        function ownScale(element) {
            const transform = getComputedStyle(element).transform;
            if (!transform || transform === 'none') {
                return 1;
            }
            const match = transform.match(/matrix(3d)?\\(([^)]+)\\)/);
            if (!match) {
                return 1;
            }
            const values = match[2].split(',').map(parseFloat);
            return Math.hypot(values[0], values[1]) || 1;
        }

        function cumulativeScale(element, root) {
            if (!element || element === root.parentElement) {
                return 1;
            }
            if (scaleCache.has(element)) {
                return scaleCache.get(element);
            }
            const scale = ownScale(element) * cumulativeScale(element.parentElement, root);
            scaleCache.set(element, scale);
            return scale;
        }

        function fontName(fontFamily) {
            const names = fontFamily
                .split(',')
                .map((name) => name.trim().replace(/^["']|["']$/g, ''))
                .filter(Boolean);
            // Scribd names embedded fonts ff0, ff1, ...; the next entry is
            // the original font's closest system equivalent.
            const real = names.find((name) => !/^ff[0-9a-z]+$/i.test(name));
            return real || names[0] || '';
        }

        const measureContext = document.createElement('canvas').getContext('2d');

        // Scribd stacks text and image layers (e.g. text z=2, images z=3,
        // text z=4). Text in a lower layer can be hidden under an image.
        function layerZ(element) {
            const layer = element.closest('.text_layer, .image_layer');
            if (!layer) {
                return 0;
            }
            return parseInt(getComputedStyle(layer).zIndex, 10) || 0;
        }

        return pageNumbers.map((pageNum) => {
            const outer = document.getElementById(`outer_page_${pageNum}`);
            if (!outer) {
                return {pageNum, width: 0, height: 0, runs: [], images: []};
            }

            const base = outer.getBoundingClientRect();
            const textRoots = outer.querySelectorAll('.text_layer');
            const roots = textRoots.length ? Array.from(textRoots) : [outer];
            const runs = [];

            for (const root of roots) {
                const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
                let node;
                while ((node = walker.nextNode())) {
                    const text = node.textContent;
                    if (!text) {
                        continue;
                    }

                    const parent = node.parentElement;
                    const style = getComputedStyle(parent);
                    if (style.visibility === 'hidden' || style.display === 'none') {
                        continue;
                    }

                    const range = document.createRange();
                    range.selectNodeContents(node);
                    const rect = range.getBoundingClientRect();
                    if (rect.width === 0 && rect.height === 0) {
                        continue;
                    }

                    const size = parseFloat(style.fontSize) * cumulativeScale(parent, outer);
                    const weight = parseInt(style.fontWeight, 10) || 400;
                    const family = fontName(style.fontFamily);

                    // Width of the visible glyphs (trailing spaces carry
                    // Scribd's huge word-spacing, so leave them out) and the
                    // width the same text takes in the substitute font Word
                    // will use. Their ratio lets the DOCX keep line widths.
                    let visibleWidth = 0;
                    let fallbackWidth = 0;
                    let visibleLeft = 0;
                    measureContext.font = `${style.fontStyle} ${weight} ${size}px "${family}"`;
                    const spaceWidth = measureContext.measureText(' ').width;
                    const trimmed = text.replace(/\\s+$/, '');
                    const lead = trimmed.length - trimmed.replace(/^\\s+/, '').length;
                    if (trimmed.length > lead) {
                        const visibleRange = document.createRange();
                        visibleRange.setStart(node, lead);
                        visibleRange.setEnd(node, trimmed.length);
                        const visibleRect = visibleRange.getBoundingClientRect();
                        visibleWidth = visibleRect.width;
                        visibleLeft = visibleRect.left - base.left;
                        fallbackWidth = measureContext.measureText(
                            trimmed.slice(lead).replace(/\\u00a0/g, ' ')
                        ).width;
                    }

                    runs.push({
                        text,
                        vx: visibleLeft,
                        vw: visibleWidth,
                        fw: fallbackWidth,
                        sw: spaceWidth,
                        x: rect.left - base.left,
                        y: rect.top - base.top,
                        w: rect.width,
                        size,
                        color: style.color,
                        font: family,
                        bold: weight >= 600 || /bold|black|heavy/i.test(family),
                        italic: style.fontStyle !== 'normal' || /italic|oblique/i.test(family),
                        spacing: (parseFloat(style.letterSpacing) || 0) * cumulativeScale(parent, outer),
                        z: layerZ(parent)
                    });
                }
            }

            // Scribd reuses one image as a sprite and shows part of it with
            // CSS clip: rect(top, right, bottom, left). Report the visible
            // area plus crop fractions.
            function clipFractions(image) {
                const clip = getComputedStyle(image).clip;
                const width = image.offsetWidth;
                const height = image.offsetHeight;
                const crop = {top: 0, right: 1, bottom: 1, left: 0};
                const match = clip && clip.match(/rect\\(([^)]+)\\)/);
                if (!match || !width || !height) {
                    return crop;
                }
                const parts = match[1].split(/[,\\s]+/).filter(Boolean);
                if (parts.length !== 4) {
                    return crop;
                }
                const value = (part, fallback, total) =>
                    part === 'auto' ? fallback : Math.min(1, Math.max(0, parseFloat(part) / total));
                crop.top = value(parts[0], 0, height);
                crop.right = value(parts[1], 1, width);
                crop.bottom = value(parts[2], 1, height);
                crop.left = value(parts[3], 0, width);
                return crop;
            }

            const images = Array.from(outer.querySelectorAll('img'))
                .map((image) => {
                    const rect = image.getBoundingClientRect();
                    const crop = clipFractions(image);
                    // Also cut away anything outside the page box.
                    const left = Math.max(rect.left + crop.left * rect.width, base.left);
                    const right = Math.min(rect.left + crop.right * rect.width, base.right);
                    const top = Math.max(rect.top + crop.top * rect.height, base.top);
                    const bottom = Math.min(rect.top + crop.bottom * rect.height, base.bottom);
                    return {
                        src: image.currentSrc || image.src || '',
                        x: left - base.left,
                        y: top - base.top,
                        w: right - left,
                        h: bottom - top,
                        z: layerZ(image),
                        crop: rect.width && rect.height ? {
                            left: (left - rect.left) / rect.width,
                            top: (top - rect.top) / rect.height,
                            right: (rect.right - right) / rect.width,
                            bottom: (rect.bottom - bottom) / rect.height
                        } : null
                    };
                })
                .filter((image) => image.src && image.w >= 1 && image.h >= 1 && image.w * image.h >= 16);

            return {
                pageNum,
                width: base.width,
                height: base.height,
                runs,
                images
            };
        });
        """,
        list(page_numbers),
    )
