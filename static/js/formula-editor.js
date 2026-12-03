// ============================================================
// FORMULA EDITOR
// ============================================================


// ============================================================
// EXISTING FORMULA
// ============================================================

let formulaElements = [];


if (
    typeof existingFormulaStructure
    !==
    "undefined"
    &&
    Array.isArray(
        existingFormulaStructure
    )
) {

    formulaElements =
        existingFormulaStructure;

}


// ============================================================
// DOM
// ============================================================

const formulaCanvas =
    document.getElementById(
        "formula-canvas"
    );


const formulaStructureInput =
    document.getElementById(
        "formula-structure"
    );


// ============================================================
// PREVIOUS VARIABLE MEANINGS
// ============================================================

let formulaVariableSuggestions =
    {};


const variableSuggestionDataElement =
    document.getElementById(
        "formula-variable-suggestions-data"
    );


if (
    variableSuggestionDataElement
) {

    try {

        formulaVariableSuggestions =
            JSON.parse(
                variableSuggestionDataElement
                    .textContent
            );

    }

    catch (
        error
    ) {

        formulaVariableSuggestions =
            {};

    }

}


// ============================================================
// FIND PREVIOUS MEANINGS
// ============================================================

function getPreviousMeanings(
    symbol
) {

    const key =
        String(
            symbol
            ||
            ""
        )
        .trim()
        .toLowerCase();


    if (!key) {

        return [];

    }


    const suggestions =
        formulaVariableSuggestions[
            key
        ];


    if (
        !Array.isArray(
            suggestions
        )
    ) {

        return [];

    }


    return suggestions;

}


// ============================================================
// ID
// ============================================================

function createElementId() {

    if (
        window.crypto
        &&
        typeof window.crypto.randomUUID
        ===
        "function"
    ) {

        return (
            window.crypto.randomUUID()
        );

    }


    return (
        "formula-"
        +
        Date.now()
        +
        "-"
        +
        Math.random()
            .toString(16)
            .slice(2)
    );

}


// ============================================================
// ENSURE IDS
// ============================================================

function childContainerNames(element) {
    if (element.type === "fraction") return ["numerator", "denominator"];
    if (element.type === "radical") return ["radicand"];
    return [];
}

function ensureIds(elements) {
    for (const element of elements) {
        if (!element.id) element.id = createElementId();
        if (typeof element.meaning !== "string") element.meaning = "";

        for (const name of childContainerNames(element)) {
            if (!Array.isArray(element[name])) element[name] = [];
            ensureIds(element[name]);
        }
    }
}


ensureIds(
    formulaElements
);


// ============================================================
// INSERTION LOCATION
// ============================================================

let activeContainer =
    formulaElements;


let insertionIndex =
    formulaElements.length;


let formulaKeyboardActive =
    false;


// A browser does not reliably emit a dblclick event for the secondary mouse
// button, so track two quick right-clicks on the same token ourselves.
let pendingRightClickDelete =
    null;


let selectedFormulaElementId =
    null;


// ============================================================
// UPDATE STRUCTURE
// ============================================================

function updateFormulaStructure() {

    if (
        !formulaStructureInput
    ) {

        return;

    }


    formulaStructureInput.value =
        JSON.stringify(
            formulaElements
        );

}


// ============================================================
// FOCUS
// ============================================================

function focusFormula() {

    formulaKeyboardActive =
        true;


    if (
        !formulaCanvas
    ) {

        return;

    }


    try {

        formulaCanvas.focus(
            {
                preventScroll:
                    true
            }
        );

    }

    catch (
        error
    ) {

        formulaCanvas.focus();

    }

}


// ============================================================
// GROUPING BRACKETS
// ============================================================

// Brackets only organise a formula, so unlike other symbols they do not need
// a student-written description.
function isGroupingBracketSymbol(
    value
) {

    return [
        "(",
        ")",
        "{",
        "}",
        "[",
        "]",
    ].includes(
        value
    );

}


// ============================================================
// ADD ELEMENT
// ============================================================

function addElement(
    type,
    value = ""
) {

    clearSelectedFormulaElement();

    const element = {

        id:
            createElementId(),

        type:
            type,

        value:
            value,

        meaning:
            ""

    };


    activeContainer.splice(
        insertionIndex,
        0,
        element
    );


    insertionIndex++;


    renderFormula();


    if (
        type
        ===
        "variable"
    ) {

        formulaKeyboardActive =
            false;


        showEditor(
            element
        );


        return;

    }


    if (
        type
        ===
        "symbol"
    ) {

        if (
            isGroupingBracketSymbol(
                value
            )
        ) {

            focusFormula();


            return;

        }

        formulaKeyboardActive =
            false;


        showEditor(
            element
        );


        return;

    }


    if (
        type
        ===
        "number"
        &&
        value
        ===
        ""
    ) {

        formulaKeyboardActive =
            false;


        showEditor(
            element
        );


        return;

    }


    focusFormula();

}


// ============================================================
// KEYBOARD NUMBER
// ============================================================

function addKeyboardNumberCharacter(
    character
) {

    const previousIndex =
        insertionIndex
        -
        1;


    if (
        previousIndex
        >=
        0
    ) {

        const previous =
            activeContainer[
                previousIndex
            ];


        if (
            previous
            &&
            previous.type
            ===
            "number"
        ) {

            const currentValue =
                String(
                    previous.value
                    ||
                    ""
                );


            if (
                character
                ===
                "."
            ) {

                if (
                    currentValue.includes(
                        "."
                    )
                ) {

                    return;

                }


                previous.value =
                    currentValue
                    +
                    ".";

            }

            else {

                previous.value =
                    currentValue
                    +
                    character;

            }


            renderFormula();


            focusFormula();


            return;

        }

    }


    if (
        character
        ===
        "."
    ) {

        addElement(
            "number",
            "0."
        );

    }

    else {

        addElement(
            "number",
            character
        );

    }

}


// ============================================================
// RENDER
// ============================================================

function renderFormula() {

    updateFormulaStructure();


    if (
        !formulaCanvas
    ) {

        return;

    }


    formulaCanvas.innerHTML =
        "";


    renderContainer(
        formulaCanvas,
        formulaElements
    );

}


// ============================================================
// RENDER CONTAINER
// ============================================================

function renderContainer(
    parent,
    elements
) {

    const container =
        document.createElement(
            "div"
        );


    container.className =
        "formula-container";


    if (
        elements.length
        ===
        0
    ) {

        const emptyZone =
            document.createElement(
                "div"
            );


        emptyZone.className =
            "formula-empty-zone";


        emptyZone.addEventListener(
            "click",
            function (
                event
            ) {

                event.preventDefault();

                event.stopPropagation();


                selectInsertionPoint(
                    elements,
                    0,
                    emptyZone
                );

            }
        );


        container.appendChild(
            emptyZone
        );

    }


    if (
        elements.length
        >
        0
    ) {

        addInsertionZone(
            container,
            elements,
            0
        );

    }


    elements.forEach(
        function (
            element,
            index
        ) {

            const box =
                document.createElement(
                    "div"
                );


            box.className =
                "formula-element";


            box.dataset.id =
                element.id;


            if (
                selectedFormulaElementId
                ===
                element.id
            ) {

                box.classList.add(
                    "formula-element-selected"
                );

            }


            box.draggable =
                true;


            if (
                element.type
                ===
                "fraction"
            ) {

                renderFraction(
                    box,
                    element
                );

            }
            else if (element.type === "radical") {
                renderRadical(box, element);
            }

            else {

                box.textContent =
                    element.value
                    ||
                    "?";

            }


            if (
                element.meaning
            ) {

                box.title =
                    element.meaning;

            }


            box.addEventListener(
                "click",
                function (
                    event
                ) {

                    event.preventDefault();

                    event.stopPropagation();


                    selectFormulaElement(
                        element,
                        elements,
                        index,
                        box
                    );

                }
            );


            box.addEventListener(
                "dblclick",
                function (
                    event
                ) {

                    event.preventDefault();

                    event.stopPropagation();


                    if (
                        element.type
                        ===
                        "fraction"
                    ) {

                        showFractionDeletePrompt(
                            element
                        );

                    }

                    else if (element.type !== "radical") {

                        formulaKeyboardActive =
                            false;


                        showEditor(
                            element
                        );

                    }

                }
            );


            box.addEventListener(
                "contextmenu",
                function (
                    event
                ) {

                    event.preventDefault();

                    event.stopPropagation();


                    handleRightClickDelete(
                        element,
                        box
                    );

                }
            );


            box.addEventListener(
                "dragstart",
                function (
                    event
                ) {
                    event.stopPropagation();


                    event.dataTransfer
                        .setData(
                            "text/plain",
                            element.id
                        );


                    box.classList.add(
                        "dragging"
                    );

                }
            );


            box.addEventListener(
                "dragend",
                function () {

                    box.classList.remove(
                        "dragging"
                    );


                    removeDropIndicators();

                }
            );


            box.addEventListener(
                "dragover",
                function (
                    event
                ) {
                    event.stopPropagation();


                    event.preventDefault();


                    removeDropIndicators();


                    const rect =
                        box
                        .getBoundingClientRect();


                    const middle =
                        rect.left
                        +
                        rect.width
                        /
                        2;


                    if (
                        event.clientX
                        <
                        middle
                    ) {

                        box.classList.add(
                            "drop-left"
                        );

                    }

                    else {

                        box.classList.add(
                            "drop-right"
                        );

                    }

                }
            );


            box.addEventListener(
                "drop",
                function (
                    event
                ) {
                    event.stopPropagation();


                    event.preventDefault();


                    const draggedId =
                        event.dataTransfer
                        .getData(
                            "text/plain"
                        );


                    const rect =
                        box
                        .getBoundingClientRect();


                    const insertAfter =
                        (
                            event.clientX
                            >=
                            (
                                rect.left
                                +
                                rect.width / 2
                            )
                        );


                    moveElement(
                        draggedId,
                        elements,
                        element.id,
                        insertAfter
                    );

                }
            );


            container.appendChild(
                box
            );


            addInsertionZone(
                container,
                elements,
                index + 1
            );

        }
    );


    if (parent.classList.contains("formula-root-content")) {
        if (activeContainer === elements && !selectedFormulaElementId) {
            container.children[elements.length ? insertionIndex * 2 : 0]?.classList.add("active");
        }
    }

    parent.appendChild(
        container
    );

}


// ============================================================
// INSERTION ZONE
// ============================================================

function addInsertionZone(
    container,
    elements,
    index
) {

    const zone =
        document.createElement(
            "div"
        );


    zone.className =
        "formula-insertion-zone";


    zone.addEventListener(
        "click",
        function (
            event
        ) {

            event.preventDefault();

            event.stopPropagation();


            selectInsertionPoint(
                elements,
                index,
                zone
            );

        }
    );


    container.appendChild(
        zone
    );

}


// ============================================================
// SELECT INSERTION
// ============================================================

function selectInsertionPoint(
    elements,
    index,
    zone
) {

    clearSelectedFormulaElement();

    activeContainer =
        elements;


    insertionIndex =
        index;


    if (
        zone
    ) {

        zone.classList.add(
            "active"
        );

    }


    focusFormula();

}


// ============================================================
// FRACTION
// ============================================================

function renderFraction(
    box,
    fraction
) {

    const wrapper =
        document.createElement(
            "div"
        );


    wrapper.className =
        "fraction";


    const numerator =
        document.createElement(
            "div"
        );


    numerator.className =
        "fraction-numerator";


    renderContainer(
        numerator,
        fraction.numerator
    );


    const line =
        document.createElement(
            "div"
        );


    line.className =
        "fraction-line";


    const denominator =
        document.createElement(
            "div"
        );


    denominator.className =
        "fraction-denominator";


    renderContainer(
        denominator,
        fraction.denominator
    );


    wrapper.appendChild(
        numerator
    );


    wrapper.appendChild(
        line
    );


    wrapper.appendChild(
        denominator
    );


    box.appendChild(
        wrapper
    );

}


// ============================================================
// ADD FRACTION
// ============================================================

function addFraction() {

    clearSelectedFormulaElement();

    const fraction = {

        id:
            createElementId(),

        type:
            "fraction",

        value:
            "",

        meaning:
            "",

        numerator:
            [],

        denominator:
            []

    };


    activeContainer.splice(
        insertionIndex,
        0,
        fraction
    );


    activeContainer =
        fraction.numerator;


    insertionIndex =
        0;


    renderFormula();


    focusFormula();

}


// ============================================================
// REMOVE
// ============================================================

function renderRadical(box, radical) {
    box.classList.add("formula-radical-element");
    const root = document.createElement("div");
    root.className = "formula-root";

    const sign = document.createElement("button");
    sign.type = "button";
    sign.className = "formula-root-sign";
    sign.setAttribute("aria-label", "Select square root");
    root.appendChild(sign);

    const content = document.createElement("div");
    content.className = "formula-root-content";
    renderContainer(content, radical.radicand);
    content.addEventListener("click", event => {
        event.stopPropagation();
        selectInsertionPoint(radical.radicand, radical.radicand.length, content.firstElementChild.lastElementChild);
    });
    content.addEventListener("dragover", event => {
        event.preventDefault();
        event.stopPropagation();
    });
    content.addEventListener("drop", event => {
        event.preventDefault();
        event.stopPropagation();
        moveElement(event.dataTransfer.getData("text/plain"), radical.radicand, null, true);
    });
    root.appendChild(content);
    box.appendChild(root);

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "formula-remove-root";
    remove.textContent = "Remove √";
    remove.setAttribute("aria-label", "Remove square root and keep its contents");
    remove.addEventListener("click", event => {
        event.stopPropagation();
        deleteFormulaElement(radical.id);
    });
    box.appendChild(remove);
}

function addRadical() {
    clearSelectedFormulaElement();
    const radical = {id: createElementId(), type: "radical", radicand: []};
    activeContainer.splice(insertionIndex, 0, radical);
    activeContainer = radical.radicand;
    insertionIndex = 0;
    renderFormula();
    focusFormula();
}

function findElementLocation(elements, id) {
    for (const [index, element] of elements.entries()) {
        if (element.id === id) return {container: elements, index, element};
        for (const name of childContainerNames(element)) {
            const found = findElementLocation(element[name], id);
            if (found) return found;
        }
    }
    return null;
}


// ============================================================
// DELETE A FORMULA ELEMENT
// ============================================================

function clearSelectedFormulaElement() {
    selectedFormulaElementId = null;
    document.querySelectorAll(".formula-element-selected").forEach(box => {
        box.classList.remove("formula-element-selected");
    });
    formulaCanvas?.querySelectorAll(".formula-insertion-zone.active, .formula-empty-zone.active").forEach(zone => {
        zone.classList.remove("active");
    });
}


function selectFormulaElement(
    element,
    elements,
    index,
    box
) {

    clearSelectedFormulaElement();


    selectedFormulaElementId =
        element.id;


    activeContainer =
        elements;


    insertionIndex =
        index
        +
        1;


    box.classList.add(
        "formula-element-selected"
    );


    focusFormula();

}


function deleteSelectedOrPreviousFormulaElement() {

    if (
        selectedFormulaElementId
    ) {

        deleteFormulaElement(
            selectedFormulaElementId
        );


        return;

    }


    const previousElement = activeContainer[insertionIndex - 1];
    if (previousElement) {
        deleteFormulaElement(previousElement.id);
    }
}

function deleteFormulaElement(elementId) {
    const location = findElementLocation(formulaElements, elementId);
    if (!location) return;
    const {container, index, element} = location;
    clearSelectedFormulaElement();

    // Removing a square root unwraps it in place, even inside a fraction.
    const retained = element.type === "radical" ? element.radicand : [];
    container.splice(index, 1, ...retained);
    activeContainer = container;
    insertionIndex = index + retained.length;
    renderFormula();
    focusFormula();
}


// ============================================================
// DOUBLE RIGHT-CLICK TO DELETE
// ============================================================

function handleRightClickDelete(
    element,
    box
) {

    const now = Date.now();


    if (
        pendingRightClickDelete
        &&
        pendingRightClickDelete.id
        ===
        element.id
        &&
        now
        -
        pendingRightClickDelete.time
        <=
        450
    ) {

        window.clearTimeout(
            pendingRightClickDelete.timeoutId
        );


        pendingRightClickDelete =
            null;


        if (
            element.type
            ===
            "fraction"
        ) {

            showFractionDeletePrompt(
                element
            );

            return;

        }


        deleteFormulaElement(
            element.id
        );


        return;

    }


    if (
        pendingRightClickDelete
        &&
        pendingRightClickDelete.box
    ) {

        pendingRightClickDelete.box.classList.remove(
            "right-click-delete-armed"
        );

    }


    box.classList.add(
        "right-click-delete-armed"
    );


    const timeoutId = window.setTimeout(
        function () {

            if (
                pendingRightClickDelete
                &&
                pendingRightClickDelete.id
                ===
                element.id
            ) {

                box.classList.remove(
                    "right-click-delete-armed"
                );


                pendingRightClickDelete =
                    null;

            }

        },
        450
    );


    pendingRightClickDelete = {
        id: element.id,
        time: now,
        box: box,
        timeoutId: timeoutId,
    };

}


// ============================================================
// FRACTION DELETE PROMPT
// ============================================================

function showFractionDeletePrompt(
    fraction
) {

    const existingPrompt = document.getElementById(
        "formula-confirmation"
    );


    if (
        existingPrompt
    ) {

        existingPrompt.remove();

    }


    const prompt = document.createElement(
        "div"
    );


    prompt.id =
        "formula-confirmation";


    prompt.className =
        "formula-confirmation-backdrop";


    prompt.innerHTML = `

        <div
            class="formula-confirmation-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="fraction-delete-title"
        >
            <h3 id="fraction-delete-title">
                Delete fraction?
            </h3>
            <p>
                This removes the fraction and everything in its numerator and denominator.
            </p>
            <div class="formula-confirmation-actions">
                <button
                    type="button"
                    class="formula-confirmation-cancel"
                >
                    Cancel
                </button>
                <button
                    type="button"
                    class="formula-confirmation-delete"
                >
                    Delete fraction
                </button>
            </div>
        </div>

    `;


    function closePrompt() {

        prompt.remove();

    }


    prompt.addEventListener(
        "click",
        function (
            event
        ) {

            if (
                event.target
                ===
                prompt
            ) {

                closePrompt();

            }

        }
    );


    prompt.querySelector(
        ".formula-confirmation-cancel"
    ).addEventListener(
        "click",
        closePrompt
    );


    prompt.querySelector(
        ".formula-confirmation-delete"
    ).addEventListener(
        "click",
        function () {

            deleteFormulaElement(
                fraction.id
            );


            closePrompt();

        }
    );


    document.body.appendChild(
        prompt
    );


    prompt.querySelector(
        ".formula-confirmation-cancel"
    ).focus();

}


// ============================================================
// FIND AND REMOVE
// ============================================================

function containsFormulaContainer(element, container) {
    return childContainerNames(element).some(name =>
        element[name] === container || element[name].some(child => containsFormulaContainer(child, container))
    );
}


// ============================================================
// MOVE
// ============================================================

function moveElement(
    draggedId,
    targetContainer,
    targetId,
    insertAfter
) {

    const location = findElementLocation(formulaElements, draggedId);
    if (!location || draggedId === targetId || containsFormulaContainer(location.element, targetContainer)) return;

    clearSelectedFormulaElement();
    const [dragged] = location.container.splice(location.index, 1);

    let targetIndex =
        targetContainer.findIndex(
            element =>
                element.id
                ===
                targetId
        );


    if (
        targetIndex
        ===
        -1
    ) {

        targetContainer.push(
            dragged
        );


        targetIndex =
            targetContainer.length
            -
            1;

    }

    else {

        if (
            insertAfter
        ) {

            targetIndex++;

        }


        targetContainer.splice(
            targetIndex,
            0,
            dragged
        );

    }


    activeContainer =
        targetContainer;


    insertionIndex =
        targetIndex
        +
        1;


    renderFormula();


    focusFormula();

}


// ============================================================
// DRAG INDICATORS
// ============================================================

function removeDropIndicators() {

    document
        .querySelectorAll(
            ".drop-left, .drop-right"
        )
        .forEach(
            function (
                element
            ) {

                element.classList.remove(
                    "drop-left",
                    "drop-right"
                );

            }
        );

}


// ============================================================
// HTML ATTRIBUTE ESCAPE
// ============================================================

function escapeAttribute(
    value
) {

    return String(
        value
        ||
        ""
    )
        .replace(
            /&/g,
            "&amp;"
        )
        .replace(
            /"/g,
            "&quot;"
        )
        .replace(
            /</g,
            "&lt;"
        )
        .replace(
            />/g,
            "&gt;"
        );

}


// ============================================================
// EDITOR
// ============================================================

function showEditor(
    element
) {

    if (
        element.type
        ===
        "symbol"
        &&
        isGroupingBracketSymbol(
            element.value
        )
    ) {

        return;

    }

    const existing =
        document.getElementById(
            "element-editor"
        );


    if (
        existing
    ) {

        existing.remove();

    }


    const editor =
        document.createElement(
            "div"
        );


    editor.id =
        "element-editor";


    let title =
        "Edit Element";


    let label =
        "Value";


    let placeholder =
        "Enter value";


    let valueReadOnly =
        false;


    if (
        element.type
        ===
        "variable"
    ) {

        title =
            "Define Variable";


        label =
            "Symbol";


        placeholder =
            "e.g. rf";

    }


    if (
        element.type
        ===
        "number"
    ) {

        title =
            "Enter Number";


        label =
            "Number";


        placeholder =
            "e.g. 2.4";

    }


    if (
        element.type
        ===
        "symbol"
    ) {

        title =
            "Describe Symbol";


        label =
            "Symbol";


        valueReadOnly =
            true;

    }


    editor.innerHTML = `

        <h3>
            ${title}
        </h3>


        <label>
            ${label}
        </label>


        <input
            id="element-value"
            type="text"
            value="${escapeAttribute(element.value)}"
            placeholder="${placeholder}"
            ${valueReadOnly ? "readonly" : ""}
        >


        ${
            element.type
            ===
            "variable"

                ? `

                    <label>
                        Meaning
                    </label>


                    <input
                        id="element-meaning"
                        type="text"
                        value="${escapeAttribute(element.meaning)}"
                        placeholder="e.g. Risk free rate"
                        autocomplete="off"
                    >


                    <div
                        id="previous-meaning-wrapper"
                        style="
                            display: none;
                            margin-top: 10px;
                        "
                    >

                        <label>
                            Previous meanings
                        </label>


                        <select
                            id="previous-meaning-select"
                            style="
                                width: 100%;
                                padding: 9px;
                                border: 1px solid #ccc;
                                border-radius: 7px;
                                background: white;
                            "
                        >

                            <option value="">
                                Choose a previous meaning...
                            </option>

                        </select>

                    </div>

                `

                :
                ""
        }


        ${
            element.type
            ===
            "symbol"

                ? `

                    <label>
                        Description
                        <span
                            style="
                                color: #999;
                                font-size: 11px;
                            "
                        >
                            Optional
                        </span>
                    </label>


                    <input
                        id="element-meaning"
                        type="text"
                        value="${escapeAttribute(element.meaning)}"
                        placeholder="e.g. Sum of all values"
                    >

                `

                :
                ""
        }


        <div style="margin-top: 15px;">

            <button
                id="save-element"
                type="button"
            >
                Save
            </button>


            <button
                id="delete-element"
                type="button"
            >
                Delete
            </button>

        </div>

    `;


    document.body.appendChild(
        editor
    );


    const valueInput =
        document.getElementById(
            "element-value"
        );


    const meaningInput =
        document.getElementById(
            "element-meaning"
        );


    const previousMeaningWrapper =
        document.getElementById(
            "previous-meaning-wrapper"
        );


    const previousMeaningSelect =
        document.getElementById(
            "previous-meaning-select"
        );


    // ========================================================
    // PREVIOUS MEANING DROPDOWN
    // ========================================================

    function refreshPreviousMeanings() {

        if (
            element.type
            !==
            "variable"
            ||
            !previousMeaningWrapper
            ||
            !previousMeaningSelect
        ) {

            return;

        }


        const meanings =
            getPreviousMeanings(
                valueInput.value
            );


        previousMeaningSelect.innerHTML =
            `

                <option value="">
                    Choose a previous meaning...
                </option>

            `;


        if (
            meanings.length
            ===
            0
        ) {

            previousMeaningWrapper.style.display =
                "none";


            return;

        }


        meanings.forEach(
            function (
                meaning
            ) {

                const option =
                    document.createElement(
                        "option"
                    );


                option.value =
                    meaning;


                option.textContent =
                    meaning;


                previousMeaningSelect.appendChild(
                    option
                );

            }
        );


        previousMeaningWrapper.style.display =
            "block";

    }


    if (
        element.type
        ===
        "variable"
    ) {

        valueInput.addEventListener(
            "input",
            refreshPreviousMeanings
        );


        valueInput.addEventListener(
            "change",
            refreshPreviousMeanings
        );


        if (
            previousMeaningSelect
        ) {

            previousMeaningSelect.addEventListener(
                "change",
                function () {

                    if (
                        previousMeaningSelect.value
                        &&
                        meaningInput
                    ) {

                        meaningInput.value =
                            previousMeaningSelect.value;


                        meaningInput.focus();

                    }

                }
            );

        }


        refreshPreviousMeanings();

    }


    // ========================================================
    // FOCUS
    // ========================================================

    if (
        element.type
        ===
        "symbol"
        &&
        meaningInput
    ) {

        meaningInput.focus();

    }

    else {

        valueInput.focus();


        if (
            !valueReadOnly
        ) {

            valueInput.select();

        }

    }


    // ========================================================
    // SAVE
    // ========================================================

    document
        .getElementById(
            "save-element"
        )
        .addEventListener(
            "click",
            function () {

                const value =
                    valueInput
                    .value
                    .trim();


                if (
                    !value
                ) {

                    return;

                }


                if (
                    element.type
                    ===
                    "number"
                ) {

                    if (
                        !/^(?:\d+\.?\d*|\.\d+)$/.test(
                            value
                        )
                    ) {

                        valueInput.focus();


                        return;

                    }

                }


                element.value =
                    value;


                if (
                    element.type
                    ===
                    "variable"
                    ||
                    element.type
                    ===
                    "symbol"
                ) {

                    element.meaning =
                        meaningInput
                        ?
                        meaningInput
                            .value
                            .trim()
                        :
                        "";

                }


                editor.remove();


                renderFormula();


                focusFormula();

            }
        );


    // ========================================================
    // DELETE
    // ========================================================

    document
        .getElementById(
            "delete-element"
        )
        .addEventListener(
            "click",
            function () {

                editor.remove();


                deleteFormulaElement(
                    element.id
                );

            }
        );


    // ========================================================
    // ENTER SAVES
    // ========================================================

    editor
        .querySelectorAll(
            "input"
        )
        .forEach(
            function (
                input
            ) {

                input.addEventListener(
                    "keydown",
                    function (
                        event
                    ) {

                        if (
                            event.key
                            ===
                            "Enter"
                        ) {

                            event.preventDefault();


                            document
                                .getElementById(
                                    "save-element"
                                )
                                .click();

                        }

                    }
                );

            }
        );

}


// ============================================================
// TOOLBAR
// ============================================================

const addVariableButton =
    document.getElementById(
        "add-variable-button"
    );


if (
    addVariableButton
) {

    addVariableButton.addEventListener(
        "click",
        function () {

            addElement(
                "variable"
            );

        }
    );

}


const addNumberButton =
    document.getElementById(
        "add-number-button"
    );


if (
    addNumberButton
) {

    addNumberButton.addEventListener(
        "click",
        function () {

            addElement(
                "number"
            );

        }
    );

}


const addFractionButton =
    document.getElementById(
        "add-fraction-button"
    );


if (
    addFractionButton
) {

    addFractionButton.addEventListener(
        "click",
        addFraction
    );

}


document.getElementById("add-radical-button")?.addEventListener("click", addRadical);


// ============================================================
// PICKERS
// ============================================================

function closeAllPickers() {

    document
        .querySelectorAll(
            ".formula-picker.open"
        )
        .forEach(
            function (
                picker
            ) {

                picker.classList.remove(
                    "open"
                );

            }
        );

}


document
    .querySelectorAll(
        ".picker-toggle"
    )
    .forEach(
        function (
            button
        ) {

            button.addEventListener(
                "click",
                function (
                    event
                ) {

                    event.preventDefault();

                    event.stopPropagation();


                    const picker =
                        button.closest(
                            ".formula-picker"
                        );


                    const open =
                        picker.classList.contains(
                            "open"
                        );


                    closeAllPickers();


                    if (
                        !open
                    ) {

                        picker.classList.add(
                            "open"
                        );

                    }

                }
            );

        }
    );


document
    .querySelectorAll(
        ".picker-choice"
    )
    .forEach(
        function (
            button
        ) {

            button.addEventListener(
                "click",
                function (
                    event
                ) {

                    event.preventDefault();

                    event.stopPropagation();


                    const type =
                        button.dataset
                        .elementType;


                    const value =
                        button.dataset
                        .elementValue;


                    closeAllPickers();


                    addElement(
                        type,
                        value
                    );

                }
            );

        }
    );


document.addEventListener(
    "click",
    closeAllPickers
);


// ============================================================
// KEYBOARD
// ============================================================

const keyboardOperators = {

    "+":
        "+",

    "-":
        "-",

    "*":
        "×",

    "/":
        "÷",

    "=":
        "=",

    "<":
        "<",

    ">":
        ">"

};


document.addEventListener(
    "keydown",
    function (
        event
    ) {

        if (
            !formulaKeyboardActive
        ) {

            return;

        }


        if (
            event.ctrlKey
            ||
            event.metaKey
            ||
            event.altKey
        ) {

            return;

        }


        const active =
            document.activeElement;


        if (
            active
        ) {

            const tag =
                active.tagName
                .toLowerCase();


            if (
                tag
                ===
                "input"
                ||
                tag
                ===
                "textarea"
                ||
                tag
                ===
                "select"
            ) {

                return;

            }

        }


        const key =
            event.key;

        if (key === "√") {
            event.preventDefault();
            addRadical();
            return;
        }


        if (
            key
            ===
            "Backspace"
        ) {

            event.preventDefault();


            deleteSelectedOrPreviousFormulaElement();


            return;

        }


        if (
            /^[0-9.]$/.test(
                key
            )
        ) {

            event.preventDefault();


            addKeyboardNumberCharacter(
                key
            );


            return;

        }


        if (
            isGroupingBracketSymbol(
                key
            )
        ) {

            event.preventDefault();


            addElement(
                "symbol",
                key
            );


            return;

        }


        if (
            /^\p{L}$/u.test(
                key
            )
        ) {

            event.preventDefault();


            addElement(
                "variable",
                key
            );


            return;

        }


        if (
            Object.prototype
            .hasOwnProperty
            .call(
                keyboardOperators,
                key
            )
        ) {

            event.preventDefault();


            addElement(
                "operator",
                keyboardOperators[
                    key
                ]
            );

        }

    }
);


// ============================================================
// CANVAS
// ============================================================

if (formulaCanvas) {
    formulaCanvas.addEventListener("click", event => {
        if (event.target === formulaCanvas || event.target.parentElement === formulaCanvas) {
            selectInsertionPoint(formulaElements, formulaElements.length);
        }
    });

    document.addEventListener("click", event => {
        if (!event.target.closest(
            "#formula-canvas, .toolbar, #element-editor, #formula-confirmation, #paste-formula-modal, #paste-formula-button"
        )) {
            clearSelectedFormulaElement();
            activeContainer = formulaElements;
            insertionIndex = formulaElements.length;
            formulaKeyboardActive = false;
        }
    });
}


// ============================================================
// INITIAL
// ============================================================

renderFormula();


// ============================================================
// PASTE A FORMULA
// ============================================================

const pasteFormulaButton =
    document.getElementById(
        "paste-formula-button"
    );


const pasteFormulaModal =
    document.getElementById(
        "paste-formula-modal"
    );


const pasteFormulaEquation =
    document.getElementById(
        "paste-formula-equation"
    );


const pasteFormulaSubmit =
    document.getElementById(
        "paste-formula-submit"
    );


const pasteFormulaCancel =
    document.getElementById(
        "paste-formula-cancel"
    );


const pasteFormulaError =
    document.getElementById(
        "paste-formula-error"
    );


let pasteFormulaLastFocus =
    null;


function formulaCsrfToken() {

    const token =
        document.querySelector(
            'input[name="csrfmiddlewaretoken"]'
        );


    return token
        ?
        token.value
        :
        "";

}


function showPasteFormulaError(
    message
) {

    if (
        !pasteFormulaError
    ) {

        return;

    }


    pasteFormulaError.textContent =
        message;


    pasteFormulaError.hidden =
        !message;

}


function closePasteFormulaModal() {

    if (
        !pasteFormulaModal
    ) {

        return;

    }


    pasteFormulaModal.hidden =
        true;


    pasteFormulaModal.setAttribute(
        "aria-hidden",
        "true"
    );


    document.body.classList.remove(
        "formula-paste-open"
    );


    if (
        pasteFormulaLastFocus
    ) {

        pasteFormulaLastFocus.focus();

    }

}


function openPasteFormulaModal() {

    if (
        !pasteFormulaModal
        ||
        !pasteFormulaEquation
    ) {

        return;

    }


    pasteFormulaLastFocus =
        document.activeElement;


    pasteFormulaModal.hidden =
        false;


    pasteFormulaModal.setAttribute(
        "aria-hidden",
        "false"
    );


    showPasteFormulaError(
        ""
    );


    pasteFormulaEquation.focus();


    document.body.classList.add(
        "formula-paste-open"
    );

}


let formulaImportToastTimeout =
    null;


function showFormulaImportToast(
    message,
    partial = false
) {

    if (
        !message
    ) {

        return;

    }


    const existingToast =
        document.getElementById(
            "formula-import-toast"
        );


    if (
        existingToast
    ) {

        existingToast.remove();

    }


    if (
        formulaImportToastTimeout
    ) {

        clearTimeout(
            formulaImportToastTimeout
        );

    }


    const toast =
        document.createElement(
            "div"
        );


    toast.id =
        "formula-import-toast";


    toast.className =
        "formula-import-toast"
        +
        (partial ? " formula-import-toast-partial" : "");


    toast.setAttribute(
        "role",
        "status"
    );


    toast.textContent =
        message;


    document.body.appendChild(
        toast
    );


    requestAnimationFrame(
        function () {

            toast.classList.add(
                "is-visible"
            );

        }
    );


    formulaImportToastTimeout =
        setTimeout(
            function () {

                toast.classList.remove(
                    "is-visible"
                );


                setTimeout(
                    function () {

                        toast.remove();

                    }, 220
                );

            },
            4200
        );

}


async function pasteFormulaIntoBuilder() {

    if (
        !pasteFormulaButton
        ||
        !pasteFormulaEquation
        ||
        !pasteFormulaSubmit
    ) {

        return;

    }


    const equation =
        pasteFormulaEquation.value.trim();


    if (
        !equation
    ) {

        showPasteFormulaError(
            "Paste one equation to add it."
        );


        pasteFormulaEquation.focus();


        return;

    }


    pasteFormulaSubmit.disabled =
        true;


    pasteFormulaSubmit.textContent =
        "Adding…";


    showPasteFormulaError(
        ""
    );


    try {

        const response =
            await fetch(
                pasteFormulaButton.dataset.parseUrl,
                {
                    method:
                        "POST",

                    credentials:
                        "same-origin",

                    headers: {
                        "Content-Type":
                            "application/json",

                        "Accept":
                            "application/json",

                        "X-CSRFToken":
                            formulaCsrfToken(),
                    },

                    body:
                        JSON.stringify(
                            {
                                equation:
                                    equation,
                            }
                        ),
                }
            );


        let data =
            {};


        try {

            data =
                await response.json();

        }

        catch (
            error
        ) {

            data =
                {};

        }


        if (
            !response.ok
            ||
            !Array.isArray(
                data.structure
            )
        ) {

            showPasteFormulaError(
                data.error
                ||
                "We could not read that equation. You can still build it manually."
            );


            return;

        }


        if (
            data.structure.length
            ===
            0
        ) {

            closePasteFormulaModal();


            showFormulaImportToast(
                data.message
                ||
                "No recognised formula parts were added.",
                true
            );


            return;

        }


        formulaElements =
            data.structure;


        ensureIds(
            formulaElements
        );


        activeContainer =
            formulaElements;


        insertionIndex =
            formulaElements.length;


        clearSelectedFormulaElement();


        renderFormula();


        closePasteFormulaModal();


        focusFormula();


        showFormulaImportToast(
            data.message
            ||
            "Added the formula to the builder.",
            Boolean(
                data.partial
            )
        );

    }

    catch (
        error
    ) {

        showPasteFormulaError(
            "There was a connection problem. Please try again."
        );

    }

    finally {

        pasteFormulaSubmit.disabled =
            false;


        pasteFormulaSubmit.textContent =
            "Add to builder";

    }

}


if (
    pasteFormulaButton
) {

    pasteFormulaButton.addEventListener(
        "click",
        openPasteFormulaModal
    );

}


if (
    pasteFormulaCancel
) {

    pasteFormulaCancel.addEventListener(
        "click",
        closePasteFormulaModal
    );

}


if (
    pasteFormulaSubmit
) {

    pasteFormulaSubmit.addEventListener(
        "click",
        pasteFormulaIntoBuilder
    );

}


if (
    pasteFormulaEquation
) {

    pasteFormulaEquation.addEventListener(
        "keydown",
        function (
            event
        ) {

            if (
                event.key
                ===
                "Enter"
                &&
                (event.ctrlKey || event.metaKey)
            ) {

                event.preventDefault();


                pasteFormulaIntoBuilder();

            }

        }
    );

}


if (
    pasteFormulaModal
) {

    pasteFormulaModal.addEventListener(
        "click",
        function (
            event
        ) {

            if (
                event.target
                ===
                pasteFormulaModal
            ) {

                closePasteFormulaModal();

            }

        }
    );


    document.addEventListener(
        "keydown",
        function (
            event
        ) {

            if (
                event.key
                ===
                "Escape"
                &&
                !pasteFormulaModal.hidden
            ) {

                closePasteFormulaModal();

            }

        }
    );

}
