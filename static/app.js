/**
 * Taggy - Core Frontend Module
 * Provides shared utilities and components.
 */

// ============================================================================
// Utility Functions
// ============================================================================

/**
 * Fetch wrapper that throws on non-OK responses and returns JSON.
 * @param {string} url - The URL to fetch.
 * @param {object} options - Fetch options.
 * @returns {Promise<any>} Parsed JSON response.
 */
export async function fetchJSON(url, options = {}) {
    const res = await fetch(url, options);
    if (!res.ok) {
        const text = await res.text();
        throw new Error(`HTTP ${res.status}: ${text || res.statusText}`);
    }
    return res.json();
}

/**
 * Escape HTML special characters to prevent XSS.
 * @param {string} unsafe - Untrusted string.
 * @returns {string} HTML‑escaped string.
 */
export function escapeHtml(unsafe) {
    if (!unsafe) return '';
    return String(unsafe).replace(/[&<>]/g, function (m) {
        if (m === '&') return '&amp;';
        if (m === '<') return '&lt;';
        if (m === '>') return '&gt;';
        return m;
    });
}

/**
 * Format an ISO timestamp into a human‑readable locale string.
 * @param {string} isoString - ISO 8601 timestamp.
 * @returns {string} Formatted date/time or 'never'.
 */
export function formatTimestamp(isoString) {
    if (!isoString) return 'never';
    try {
        return new Date(isoString).toLocaleString();
    } catch {
        return isoString;
    }
}


// ============================================================================
// Genre Autocomplete Component
// ============================================================================

/**
 * Attach genre autocomplete to an input element.
 * Supports comma-separated lists – suggestions based on the last token.
 * Suggestions are sorted by relevance: exact match > starts with > shorter length > alphabetical.
 */
export function setupGenreAutocomplete(input, customFetch = null) {
    // Handle case where customFetch is an array (master genres list)
    let fetchSuggestions;
    if (Array.isArray(customFetch)) {
        fetchSuggestions = async (query) => {
            const lowerQuery = query.toLowerCase();
            // Filter genres that include the query
            const matches = customFetch.filter(g => g.toLowerCase().includes(lowerQuery));
            // Sort by relevance: exact match > starts with > shorter length > alphabetical
            return matches.sort((a, b) => {
                const aLower = a.toLowerCase();
                const bLower = b.toLowerCase();
                
                // Exact match
                const aExact = aLower === lowerQuery ? 1 : 0;
                const bExact = bLower === lowerQuery ? 1 : 0;
                if (aExact !== bExact) return bExact - aExact;
                
                // Starts with query
                const aStarts = aLower.startsWith(lowerQuery) ? 1 : 0;
                const bStarts = bLower.startsWith(lowerQuery) ? 1 : 0;
                if (aStarts !== bStarts) return bStarts - aStarts;
                
                // Shorter length
                if (a.length !== b.length) return a.length - b.length;
                
                // Alphabetical
                return aLower.localeCompare(bLower);
            }).slice(0, 10); // Limit to 10 suggestions
        };
    } else {
        fetchSuggestions = customFetch || (async (query) => {
            const data = await fetchJSON(`/api/genre/suggest?q=${encodeURIComponent(query)}`);
            return data.suggestions || [];
        });
    }

    let dropdown = null;
    let activeIndex = -1;

    function hideDropdown() {
        if (dropdown) {
            dropdown.remove();
            dropdown = null;
            activeIndex = -1;
        }
    }

    function getTokens() {
        const raw = input.value;
        const tokens = raw.split(',').map(t => t.trim()).filter(t => t !== '');
        const lastToken = tokens.length ? tokens[tokens.length - 1] : '';
        const rawTokens = raw.split(',');
        const lastRawToken = rawTokens.length ? rawTokens[rawTokens.length - 1] : '';
        return { tokens, lastToken, rawTokens, lastRawToken };
    }

    /**
     * Score and sort suggestions based on the query.
     * Higher score = more relevant.
     */
    function sortSuggestions(suggestions, query) {
        const lowerQuery = query.toLowerCase();
        return suggestions.sort((a, b) => {
            const aLower = a.toLowerCase();
            const bLower = b.toLowerCase();

            // 1. Exact match gets highest priority
            const aExact = aLower === lowerQuery ? 1 : 0;
            const bExact = bLower === lowerQuery ? 1 : 0;
            if (aExact !== bExact) return bExact - aExact;

            // 2. Starts with query
            const aStarts = aLower.startsWith(lowerQuery) ? 1 : 0;
            const bStarts = bLower.startsWith(lowerQuery) ? 1 : 0;
            if (aStarts !== bStarts) return bStarts - aStarts;

            // 3. Shorter length is better (closer match)
            if (a.length !== b.length) return a.length - b.length;

            // 4. Alphabetical as tiebreaker
            return aLower.localeCompare(bLower);
        });
    }

    async function showDropdown(suggestions, query) {
        hideDropdown();
        if (!suggestions.length) return;

        // Sort only when using the default fetcher (not custom)
        let sortedSuggestions = suggestions;
        if (!customFetch) {
            sortedSuggestions = sortSuggestions(suggestions, query);
        }

        dropdown = document.createElement('div');
        dropdown.className = 'suggestions-dropdown';

        sortedSuggestions.forEach((item, idx) => {
            const div = document.createElement('div');
            div.className = 'suggestion-item';
            div.textContent = item;
            div.addEventListener('click', () => {
                const { rawTokens } = getTokens();
                rawTokens[rawTokens.length - 1] = item;
                input.value = rawTokens.join(',');
                hideDropdown();
                input.focus();
            });
            dropdown.appendChild(div);
        });

        const wrapper = input.parentNode;
        if (window.getComputedStyle(wrapper).position === 'static') {
            wrapper.style.position = 'relative';
        }
        wrapper.appendChild(dropdown);
    }

    async function handleInput() {
        const { lastToken } = getTokens();
        if (lastToken.length < 2) {
            hideDropdown();
            return;
        }
        try {
            const suggestions = await fetchSuggestions(lastToken);
            await showDropdown(suggestions, lastToken);
        } catch (err) {
            console.warn('Autocomplete fetch failed:', err);
            hideDropdown();
        }
    }

    input.addEventListener('input', handleInput);
    input.addEventListener('keydown', (e) => {
        if (!dropdown) return;
        const items = dropdown.querySelectorAll('.suggestion-item');
        if (e.key === 'ArrowDown') {
            e.preventDefault();
            activeIndex = Math.min(activeIndex + 1, items.length - 1);
            items.forEach((item, i) => item.classList.toggle('active', i === activeIndex));
        } else if (e.key === 'ArrowUp') {
            e.preventDefault();
            activeIndex = Math.max(activeIndex - 1, 0);
            items.forEach((item, i) => item.classList.toggle('active', i === activeIndex));
        } else if (e.key === 'Enter' && activeIndex >= 0) {
            e.preventDefault();
            items[activeIndex].click();
        } else if (e.key === 'Escape') {
            hideDropdown();
        }
    });

    document.addEventListener('click', (e) => {
        if (!input.contains(e.target) && !dropdown?.contains(e.target)) {
            hideDropdown();
        }
    });
}

// ============================================================================
// Selection Toolbar Component (for multi‑select / merge operations)
// ============================================================================

/**
 * Manages selection mode for a container of items (e.g., artist list).
 */
export class SelectionToolbar {
    /**
     * @param {object} options - Configuration.
     * @param {HTMLElement} options.container - Container element holding selectable items.
     * @param {Function} options.onMerge - Called with (sourcePath, targetPath) when merge is confirmed.
     * @param {Function} options.getItemPath - (el) => string path from a selectable element.
     * @param {Function} [options.isSelectable] - (el) => boolean, defaults to checking '.directory'.
     * @param {string} [options.toolbarSelector] - Selector for the toolbar element (default '#selection-toolbar').
     */
    constructor({ container, onMerge, getItemPath, isSelectable, toolbarSelector = '#selection-toolbar' }) {
        this.container = container;
        this.onMerge = onMerge;
        this.getItemPath = getItemPath;
        this.isSelectable = isSelectable || (el => el.classList.contains('directory'));

        this.toolbar = document.querySelector(toolbarSelector);
        if (!this.toolbar) {
            console.warn('Selection toolbar not found:', toolbarSelector);
            return;
        }

        this.toggleBtn = this.toolbar.querySelector('#toggle-select-mode');
        this.countSpan = this.toolbar.querySelector('#selected-count');
        this.mergeBtn = this.toolbar.querySelector('#merge-selected');

        this.selectionMode = false;
        this.firstSelected = null;   // { path, element }
        this.secondSelected = null;

        this._bindEvents();
        this.updateUI();
    }

    _bindEvents() {
        this.toggleBtn.addEventListener('click', () => {
            this.selectionMode = !this.selectionMode;
            this.updateUI();
            if (!this.selectionMode) this.clearSelection();
        });

        this.mergeBtn.addEventListener('click', async () => {
            if (!this.firstSelected || !this.secondSelected) return;
            await this.onMerge(this.secondSelected.path, this.firstSelected.path);
        });
    }

    handleItemClick(element, path) {
        if (!this.selectionMode) return false; // not handled
        if (!this.isSelectable(element)) return true; // handled but not selectable

        if (!this.firstSelected && !this.secondSelected) {
            this.firstSelected = { path, element };
            element.classList.add('selected');
        } else if (this.firstSelected && !this.secondSelected) {
            if (path === this.firstSelected.path) {
                this.firstSelected.element.classList.remove('selected');
                this.firstSelected = null;
            } else {
                this.secondSelected = { path, element };
                element.classList.add('selected');
            }
        } else if (this.firstSelected && this.secondSelected) {
            if (path === this.firstSelected.path) {
                this.firstSelected.element.classList.remove('selected');
                this.firstSelected = this.secondSelected;
                this.secondSelected = null;
            } else if (path === this.secondSelected.path) {
                this.secondSelected.element.classList.remove('selected');
                this.secondSelected = null;
            } else {
                this.secondSelected.element.classList.remove('selected');
                this.secondSelected = { path, element };
                element.classList.add('selected');
            }
        }

        this.updateUI();
        return true;
    }

    clearSelection() {
        if (this.firstSelected) {
            this.firstSelected.element.classList.remove('selected');
            this.firstSelected = null;
        }
        if (this.secondSelected) {
            this.secondSelected.element.classList.remove('selected');
            this.secondSelected = null;
        }
        this.updateUI();
    }

    updateUI() {
        const count = (this.firstSelected ? 1 : 0) + (this.secondSelected ? 1 : 0);
        this.toggleBtn.textContent = this.selectionMode ? '❌' : 'Merge';
        this.countSpan.classList.toggle('hidden', !this.selectionMode);
        this.mergeBtn.classList.toggle('hidden', !this.selectionMode);
        if (this.selectionMode) {
            this.countSpan.textContent = `${count} selected`;
            this.mergeBtn.disabled = count !== 2;
            this.container.style.cursor = 'crosshair';
        } else {
            this.container.style.cursor = '';
        }
    }
}

// ============================================================================
// AI Suggestion Ribbon Functions
// ============================================================================

/**
 * Load AI suggestions for the current album and display them as pills.
 * @param {string} artist - Artist name
 * @param {string} album - Album name
 * @param {HTMLElement} genreInput - Genre input element
 */
export async function loadAISuggestions(artist, album, genreInput) {
    const ribbon = document.getElementById('ai-suggestions-ribbon');
    const pillsContainer = document.getElementById('suggestion-pills');
    
    if (!ribbon || !pillsContainer) {
        console.warn('AI suggestion ribbon elements not found');
        return;
    }
    
    try {
        // Show loading state
        ribbon.classList.remove('hidden');
        pillsContainer.innerHTML = '<div class="genre-pill pill-loading">Loading suggestions...</div>';
        
        // Fetch suggestions from API
        const encodedArtist = encodeURIComponent(artist);
        const encodedAlbum = encodeURIComponent(album);
        const response = await fetchJSON(`/api/suggestions/album/${encodedArtist}/${encodedAlbum}`);
        
        if (!response.success) {
            throw new Error(response.error || 'Failed to load suggestions');
        }
        
        const suggestions = response.suggestions || [];
        
        // Clear container
        pillsContainer.innerHTML = '';
        
        if (suggestions.length === 0) {
            pillsContainer.innerHTML = '<div class="genre-pill pill-empty">No suggestions available</div>';
            return;
        }
        
        // Create suggestion pills
        suggestions.forEach(suggestion => {
            const pill = document.createElement('button');
            pill.className = 'genre-pill pill-suggestion';
            pill.textContent = suggestion;
            pill.title = `Click to add "${suggestion}" to genre input`;
            
            // Add click handler
            pill.addEventListener('click', () => {
                addSuggestionToInput(suggestion, genreInput);
                pill.remove(); // Remove pill after clicking
                updateRibbonVisibility();
            });
            
            pillsContainer.appendChild(pill);
        });
        
        // Update ribbon visibility
        updateRibbonVisibility();
        
    } catch (error) {
        console.error('Failed to load AI suggestions:', error);
        pillsContainer.innerHTML = '<div class="genre-pill pill-error">Failed to load suggestions</div>';
    }
}

/**
 * Add a suggestion to the genre input field.
 * @param {string} suggestion - Genre suggestion to add
 * @param {HTMLElement} genreInput - Genre input element
 */
function addSuggestionToInput(suggestion, genreInput) {
    const currentValue = genreInput.value.trim();
    const currentGenres = currentValue ? currentValue.split(',').map(g => g.trim()) : [];
    
    // Check if suggestion is already in the list
    if (currentGenres.some(g => g.toLowerCase() === suggestion.toLowerCase())) {
        return; // Already present
    }
    
    // Add suggestion to the list
    if (currentValue) {
        genreInput.value = currentValue + ',' + suggestion;
    } else {
        genreInput.value = suggestion;
    }
    
    // Trigger input event for autocomplete
    genreInput.dispatchEvent(new Event('input', { bubbles: true }));
    
    // Focus the input
    genreInput.focus();
}

/**
 * Update ribbon visibility based on pill count.
 */
function updateRibbonVisibility() {
    const ribbon = document.getElementById('ai-suggestions-ribbon');
    const pillsContainer = document.getElementById('suggestion-pills');
    
    if (!ribbon || !pillsContainer) return;
    
    const hasPills = pillsContainer.children.length > 0;
    const isEmpty = pillsContainer.innerHTML.includes('pill-empty') || 
                    pillsContainer.innerHTML.includes('pill-error') ||
                    pillsContainer.innerHTML.includes('pill-loading');
    
    if (hasPills && !isEmpty) {
        ribbon.classList.remove('hidden');
    } else {
        ribbon.classList.add('hidden');
    }
}

/**
 * Initialize AI suggestion ribbon functionality.
 * @param {HTMLElement} genreInput - Genre input element
 */
export function initAISuggestionRibbon(genreInput) {
    const ribbon = document.getElementById('ai-suggestions-ribbon');
    const refreshBtn = document.getElementById('refresh-suggestions');
    
    if (!ribbon || !refreshBtn) {
        console.warn('AI suggestion ribbon elements not found');
        return;
    }
    
    // Add refresh button handler
    refreshBtn.addEventListener('click', async () => {
        const artist = genreInput.dataset.artist;
        const album = genreInput.dataset.album;
        
        if (!artist || !album) {
            console.warn('No artist/album data available for refresh');
            return;
        }
        
        // Clear cache for this album and reload
        try {
            const encodedArtist = encodeURIComponent(artist);
            const encodedAlbum = encodeURIComponent(album);
            
            // Clear cache for this specific album
            await fetch(`/api/suggestions/clear_cache`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ artist, album })
            });
            
            // Reload suggestions
            await loadAISuggestions(artist, album, genreInput);
            
        } catch (error) {
            console.error('Failed to refresh suggestions:', error);
        }
    });
    
    // Initial ribbon setup
    updateRibbonVisibility();
}

/**
 * Check AI suggestion service status.
 * @returns {Promise<object>} Service status
 */
export async function checkAISuggestionStatus() {
    try {
        const response = await fetchJSON('/api/suggestions/status');
        return response;
    } catch (error) {
        console.error('Failed to check AI suggestion status:', error);
        return {
            success: false,
            ai_available: false,
            error: error.message
        };
    }
}
