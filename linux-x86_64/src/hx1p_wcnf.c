#define _GNU_SOURCE
#include "hx1p_wcnf.h"

#include <ctype.h>
#include <limits.h>
#include <string.h>

typedef struct {
    FILE *file;
    uint64_t line;
    uint64_t token_line;
    bool at_start;
    char text[64];
} reader_t;

static int token(reader_t *reader)
{
    int ch;
    while ((ch = fgetc(reader->file)) != EOF) {
        if (ch == '\n') {
            ++reader->line;
            reader->at_start = true;
        } else if (reader->at_start && ch == 'c') {
            while ((ch = fgetc(reader->file)) != EOF && ch != '\n') {
                if (ch == '\0') {
                    return -1;
                }
            }
            if (ch == '\n') {
                ++reader->line;
            }
        } else if (!isspace(ch)) {
            break;
        }
    }
    if (ch == EOF) {
        return ferror(reader->file) ? -1 : 0;
    }
    reader->token_line = reader->line;
    reader->at_start = false;
    size_t length = 0;
    do {
        if (length + 1 >= sizeof(reader->text) || ch == '\0') {
            return -1;
        }
        reader->text[length++] = (char)ch;
        ch = fgetc(reader->file);
    } while (ch != EOF && !isspace(ch));
    if (ch == '\n') {
        ++reader->line;
        reader->at_start = true;
    }
    reader->text[length] = '\0';
    return 1;
}

static bool unsigned64(const char *text, uint64_t *out)
{
    hx1p_u128_t value;
    if (!hx1p_cost_parse(text, &value) || value.hi != 0) {
        return false;
    }
    *out = value.lo;
    return true;
}

static bool literal(const char *text, int32_t *out)
{
    bool negative = *text == '-';
    uint64_t magnitude;
    if (!unsigned64(text + (negative ? 1 : 0), &magnitude) || magnitude >= INT32_MAX ||
        (negative && magnitude == 0)) {
        return false;
    }
    *out = negative ? -(int32_t)magnitude : (int32_t)magnitude;
    return true;
}

static hx1p_result_t parse(FILE *file, const hx1p_wcnf_t *capacity, hx1p_wcnf_t *out)
{
    reader_t reader = {.file = file, .line = 1, .at_start = true};
    bool header = false;
    uint64_t declared_vars = 0;
    uint64_t declared_clauses = 0;
    uint64_t top = 0;
    int state = token(&reader);
    if (state == 1 && strcmp(reader.text, "p") == 0) {
        header = true;
        uint64_t line = reader.token_line;
        if (token(&reader) != 1 || reader.token_line != line || strcmp(reader.text, "wcnf") != 0 ||
            token(&reader) != 1 || reader.token_line != line || !unsigned64(reader.text, &declared_vars) ||
            token(&reader) != 1 || reader.token_line != line || !unsigned64(reader.text, &declared_clauses) ||
            declared_vars >= INT32_MAX || declared_clauses > UINT32_MAX) {
            return HX1P_INVALID;
        }
        state = token(&reader);
        if (state == 1 && reader.token_line == line) {
            if (!unsigned64(reader.text, &top) || top == 0) {
                return HX1P_INVALID;
            }
            state = token(&reader);
            if (state == 1 && reader.token_line == line) {
                return HX1P_INVALID;
            }
        }
    }
    uint32_t max_var = 0;
    uint32_t clauses = 0;
    uint32_t literals = 0;
    hx1p_u128_t total = {0};
    while (state == 1) {
        uint64_t weight = 0;
        if (strcmp(reader.text, "h") != 0) {
            if (!unsigned64(reader.text, &weight) || weight == 0) {
                return HX1P_INVALID;
            }
            if (top != 0 && weight >= top) {
                weight = 0;
            }
        }
        if (clauses == UINT32_MAX || (capacity != NULL && clauses >= capacity->clauses)) {
            return HX1P_LIMIT;
        }
        if (!hx1p_cost_add(total, weight, &total)) {
            return HX1P_INVALID;
        }
        uint32_t begin = literals;
        for (;;) {
            int32_t item;
            if (token(&reader) != 1 || !literal(reader.text, &item)) {
                return HX1P_INVALID;
            }
            if (item == 0) {
                break;
            }
            uint32_t index = hx1p_var(item);
            if (index > max_var) {
                max_var = index;
            }
            if ((header && index > declared_vars) || (capacity != NULL && index > capacity->variables)) {
                return HX1P_INVALID;
            }
            if (literals == UINT32_MAX || (capacity != NULL && literals >= capacity->literal_count)) {
                return HX1P_LIMIT;
            }
            if (capacity != NULL) {
                capacity->literals[literals] = item;
            }
            ++literals;
        }
        if (capacity != NULL) {
            capacity->rows[clauses] = (hx1p_clause_t){begin, literals - begin, weight};
        }
        ++clauses;
        state = token(&reader);
    }
    if (state < 0 || (header && clauses != declared_clauses) || (!header && clauses == 0)) {
        return HX1P_INVALID;
    }
    out->variables = header ? (uint32_t)declared_vars : max_var;
    out->clauses = clauses;
    out->literal_count = literals;
    return HX1P_OK;
}

hx1p_result_t hx1p_wcnf_load(const char *path, hx1p_arena_t *arena, hx1p_wcnf_t *out)
{
    FILE *file;
    if ((file = fopen(path, "rb")) == NULL) {
        return HX1P_IO;
    }
    *out = (hx1p_wcnf_t){0};
    hx1p_result_t result = parse(file, NULL, out);
    if (result == HX1P_OK) {
        out->rows = hx1p_arena_alloc(arena, out->clauses, sizeof(*out->rows), _Alignof(hx1p_clause_t));
        out->literals = hx1p_arena_alloc(arena, out->literal_count, sizeof(*out->literals), _Alignof(int32_t));
        if (out->rows == NULL || out->literals == NULL) {
            result = HX1P_LIMIT;
        } else if (fseeko(file, 0, SEEK_SET) != 0) {
            result = HX1P_IO;
        } else {
            hx1p_wcnf_t second = {0};
            result = parse(file, out, &second);
            if (result == HX1P_OK && (second.variables != out->variables || second.clauses != out->clauses ||
                                     second.literal_count != out->literal_count)) {
                result = HX1P_INVALID;
            }
        }
    }
    fclose(file);
    return result;
}

bool hx1p_hard_up(const hx1p_wcnf_t *formula, int8_t *assignment)
{
    bool changed;
    do {
        changed = false;
        for (uint32_t i = 0; i < formula->clauses; ++i) {
            hx1p_clause_t row = formula->rows[i];
            if (row.weight != 0) {
                continue;
            }
            int32_t unit = 0;
            bool multiple = false;
            bool satisfied = false;
            for (uint32_t j = 0; j < row.count; ++j) {
                int32_t lit = formula->literals[row.offset + j];
                int value = hx1p_value(lit, assignment);
                if (value > 0) {
                    satisfied = true;
                    break;
                }
                if (value == 0) {
                    multiple |= unit != 0 && unit != lit;
                    unit = lit;
                }
            }
            if (!satisfied && !multiple) {
                if (unit == 0) {
                    return false;
                }
                assignment[hx1p_var(unit)] = unit > 0 ? 1 : -1;
                changed = true;
            }
        }
    } while (changed);
    return true;
}

bool hx1p_exact_witness(const hx1p_wcnf_t *formula, const int8_t *assignment, hx1p_u128_t *out)
{
    *out = (hx1p_u128_t){0};
    for (uint32_t i = 1; i <= formula->variables; ++i) {
        if (assignment[i] != 1 && assignment[i] != -1) {
            return false;
        }
    }
    for (uint32_t i = 0; i < formula->clauses; ++i) {
        hx1p_clause_t row = formula->rows[i];
        bool satisfied = false;
        for (uint32_t j = 0; j < row.count && !satisfied; ++j) {
            satisfied = hx1p_value(formula->literals[row.offset + j], assignment) > 0;
        }
        if (!satisfied && (row.weight == 0 || !hx1p_cost_add(*out, row.weight, out))) {
            return false;
        }
    }
    return true;
}

static bool add_signed_literal(const char *text, uint32_t variables, int8_t *assignment, bool *done)
{
    int32_t item;
    if (*done || !literal(text, &item)) {
        return false;
    }
    if (item == 0) {
        *done = true;
        return true;
    }
    uint32_t var = hx1p_var(item);
    if (var > variables || assignment[var] != 0) {
        return false;
    }
    assignment[var] = item > 0 ? 1 : -1;
    return true;
}

static int after_spaces(FILE *file, int ch)
{
    while (ch != EOF && ch != '\n' && isspace(ch)) {
        ch = fgetc(file);
    }
    return ch;
}

static bool read_assignment(FILE *file, int ch, uint32_t variables, int8_t *assignment,
                            bool *signed_mode, bool *done)
{
    bool first = true;
    ch = after_spaces(file, ch);
    if (ch == EOF || ch == '\n') {
        return false;
    }
    while (ch != EOF && ch != '\n') {
        bool bits = first && !*signed_mode;
        uint32_t tentative = 0;
        size_t length = 0;
        char text[64];
        do {
            if (ch == '\0' || length > variables + 64u) {
                return false;
            }
            if (bits && (ch == '0' || ch == '1') && tentative < variables) {
                assignment[++tentative] = ch == '1' ? 1 : -1;
            } else {
                bits = false;
            }
            if (length + 1 < sizeof(text)) {
                text[length] = (char)ch;
            }
            ++length;
            ch = fgetc(file);
        } while (ch != EOF && !isspace(ch));
        ch = after_spaces(file, ch);
        if (bits && length == variables && (ch == EOF || ch == '\n')) {
            *done = true;
            return true;
        }
        memset(assignment + 1, 0, tentative);
        *signed_mode = true;
        if (length >= sizeof(text)) {
            return false;
        }
        text[length] = '\0';
        if (!add_signed_literal(text, variables, assignment, done)) {
            return false;
        }
        first = false;
    }
    return true;
}

bool hx1p_witness_log(FILE *file, uint32_t variables, int8_t *assignment, hx1p_u128_t *claimed)
{
    bool seen_cost = false;
    bool seen_status = false;
    bool done = false;
    bool signed_mode = false;
    int ch;
    while ((ch = fgetc(file)) != EOF) {
        ch = after_spaces(file, ch);
        if (ch == '\n' || ch == EOF) {
            continue;
        }
        int kind = ch;
        if (kind == 'c') {
            while ((ch = fgetc(file)) != EOF && ch != '\n') {
                if (ch == '\0') {
                    return false;
                }
            }
            continue;
        }
        ch = fgetc(file);
        if (ch == EOF || ch == '\n' || !isspace(ch)) {
            return false;
        }
        if (kind == 'v') {
            if (!seen_cost || done || !read_assignment(file, ch, variables, assignment, &signed_mode, &done)) {
                return false;
            }
            continue;
        }
        if ((kind != 's' && kind != 'o') || done || signed_mode) {
            return false;
        }
        char line[64];
        size_t length = 0;
        for (ch = after_spaces(file, ch); ch != EOF && ch != '\n'; ch = fgetc(file)) {
            if (ch == '\0' || length + 1 >= sizeof(line)) {
                return false;
            }
            line[length++] = (char)ch;
        }
        while (length > 0 && isspace((unsigned char)line[length - 1])) {
            --length;
        }
        line[length] = '\0';
        if (kind == 'o') {
            hx1p_u128_t cost;
            if (seen_status || !hx1p_cost_parse(line, &cost) ||
                (seen_cost && hx1p_cost_cmp(cost, *claimed) >= 0)) {
                return false;
            }
            *claimed = cost;
            seen_cost = true;
        } else {
            if (seen_status || !seen_cost ||
                (strcmp(line, "SATISFIABLE") != 0 && strcmp(line, "OPTIMUM FOUND") != 0)) {
                return false;
            }
            seen_status = true;
        }
    }
    return !ferror(file) && seen_cost && done;
}
