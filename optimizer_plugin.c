// https://gabrieleserra.ml/blog/2020-08-27-an-introduction-to-gcc-and-gccs-plugins.html

#include <gcc-plugin.h>      // Must be first GCC header
#include <plugin-version.h>  // For gcc_version
#include <options.h>         // For global_options
#include <diagnostic-core.h> // For error()
#include <stdio.h>
#include <string.h>
#include <ctype.h>
#include <stdbool.h>
#include <sys/stat.h>        // For file size
#include <libgen.h>          // For dirname/basename
#include <stdlib.h>          // For system()

// Keep the "[PLUGIN]" prefix in error() messages without GCC style warnings
#pragma GCC diagnostic ignored "-Wformat-diag"

// ANSI color codes
#define COLOR_RED     "\033[1;31m"
#define COLOR_GREEN   "\033[1;32m"
#define COLOR_YELLOW  "\033[1;33m"
#define COLOR_BLUE    "\033[1;34m"
#define COLOR_MAGENTA "\033[1;35m"
#define COLOR_CYAN    "\033[1;36m"
#define COLOR_RESET   "\033[0m"

// Colored print macros
#define PRINT_ERROR(fmt, ...) \
    fprintf(stderr, COLOR_RED "[PLUGIN] ERROR: " fmt COLOR_RESET, ##__VA_ARGS__)

#define PRINT_WARNING(fmt, ...) \
    fprintf(stderr, COLOR_YELLOW "[PLUGIN] WARNING: " fmt COLOR_RESET, ##__VA_ARGS__)

#define PRINT_INFO(fmt, ...) \
    fprintf(stderr, "[PLUGIN] " fmt, ##__VA_ARGS__)

#define PRINT_DEBUG(fmt, ...) \
    fprintf(stderr, COLOR_CYAN "[PLUGIN] DEBUG: " fmt COLOR_RESET, ##__VA_ARGS__)

// GPL compatibility declaration
int plugin_is_GPL_compatible;

typedef struct {
	bool keep_files;
	char* symbols_opt_path;
	char* symbols_canonical_path;
} my_callback_params_t;

// Peephole function: Read file, modify, write back
static void my_optimize_func(const char *filename, my_callback_params_t *my_params) {

    // Add additional check: filename extension must be .s
    if (!filename || strcmp(filename, "/dev/null") == 0) {
        return;  // Skip if no asm file
    }

	PRINT_INFO("Invoked\n");

    // Check if filename ends with .s
    size_t len = strlen(filename);
    if (len < 2 || strcmp(filename + len - 2, ".s") != 0) {
		PRINT_INFO("Skipped. Not an .s file: %s\n", filename);
        return;  // Skip if not .s file
    }

    // Create filename_optimized string with same name that filename but adding .opt before the extension
    void *mem_filename_optimized = xmalloc(len + 5); // +5 -> ".opt" + null terminator
	char *filename_optimized = (char*) mem_filename_optimized;
    if (!filename_optimized) {
        error("[PLUGIN] Memory allocation failed for filename_optimized");
        return;
    }

    strncpy(filename_optimized, filename, len - 2); // Copy without .s
    strcpy(filename_optimized + len - 2, ".opt.s");

    // Create filename_copy string with same name that filename but adding .copy before the extension
    void *mem_filename_copy = xmalloc(len + 6); // +6 -> ".opt" + null terminator
	char *filename_copy = (char*) mem_filename_copy;
    if (!filename_copy) {
        error("[PLUGIN] Memory allocation failed for filename_copy");
        free(filename_optimized);
        return;
    }

    strncpy(filename_copy, filename, len - 2); // Copy without .s
    strcpy(filename_copy + len - 2, ".copy.s");

	// Keep a copy of the original file
	if (my_params->keep_files) {

		FILE *fp_copy = fopen(filename_copy, "w");
		if (!fp_copy) {
			error("[PLUGIN] Failed to open %s for writing", filename_copy);
			free(filename_optimized);
			free(filename_copy);
			return;
		}

		// Open the original file for reading
		FILE *fp_orig = fopen(filename, "r");
		if (!fp_orig) {
			error("[PLUGIN] Failed to open %s for reading", filename);
			fclose(fp_copy);
			free(filename_optimized);
			free(filename_copy);
			return;
		}

		// Copy content of filename into filename_copy
		char buffer[4096];
		size_t bytes_read;
		while ((bytes_read = fread(buffer, 1, sizeof(buffer), fp_orig)) > 0) {
			fwrite(buffer, 1, bytes_read, fp_copy);
		}

		fclose(fp_orig);
		fclose(fp_copy);
	}

    // Execute python program named optimize_lst.py with arguments
    char command[1024];
	if (my_params->symbols_opt_path != NULL) {
		// Execute with symbols opt file and symbols canonical file
		if (my_params->symbols_canonical_path != NULL) {
			snprintf(command, sizeof(command), "python3 $GDK/tools/optimize_lst.py \"%s\" \"%s\" \"%s\" \"%s\" 1>&2", 
				filename, filename_optimized, my_params->symbols_opt_path, my_params->symbols_canonical_path);
		}
		// Execute with symbols opt file
		else {
			snprintf(command, sizeof(command), "python3 $GDK/tools/optimize_lst.py \"%s\" \"%s\" \"%s\" 1>&2", 
				filename, filename_optimized, my_params->symbols_opt_path);
		}
	}
	else {
		// Execute with no symbols files
		snprintf(command, sizeof(command), "python3 $GDK/tools/optimize_lst.py \"%s\" \"%s\" 1>&2", 
			filename, filename_optimized);
	}

    int ret = system(command);
    if (ret != 0) {
        error("[PLUGIN] Python optimizer failed with code %d", ret);
        if (!my_params->keep_files) remove(filename_optimized);
        free(filename_optimized);
		free(filename_copy);
        return;
    }

    FILE *fp_opt = fopen(filename_optimized, "r");
    if (!fp_opt) {
        error("[PLUGIN] Failed to open %s for reading", filename_optimized);
        if (!my_params->keep_files) remove(filename_optimized);
        free(filename_optimized);
		free(filename_copy);
        return;
    }

    FILE *fp = fopen(filename, "w");
    if (!fp) {
        error("[PLUGIN] Failed to open %s for writing", filename);
        fclose(fp_opt);
        if (!my_params->keep_files) remove(filename_optimized);
        free(filename_optimized);
		free(filename_copy);
        return;
    }

	// Replace content of filename with content of filename_optimized
    char buffer[4096];
    size_t bytes_read;
    while ((bytes_read = fread(buffer, 1, sizeof(buffer), fp_opt)) > 0) {
        fwrite(buffer, 1, bytes_read, fp);
    }

    fclose(fp);
    fclose(fp_opt);
	if (!my_params->keep_files) {
		// Clean up the temporary optimized file
		remove(filename_optimized);
	}

    free(filename_optimized);
	free(filename_copy);

    PRINT_INFO("Optimizer executed on: %s\n", filename);
}

static void callback(void *gcc_data, void *user_data) {
	my_callback_params_t *my_params = (my_callback_params_t *) user_data;
    my_optimize_func(global_options.x_asm_file_name, my_params);
	free(my_params);
}

// Parse a boolean plugin argument. A missing or unrecognized value means false.
static bool parse_bool_arg(const char *key, const char *value) {
	if (value != NULL) {
		if (strcasecmp(value, "true") == 0 || strcmp(value, "1") == 0) return true;
		if (strcasecmp(value, "false") == 0 || strcmp(value, "0") == 0) return false;
	}
	PRINT_WARNING("Argument '%s' expects =1/true or =0/false, treated as false\n", key);
	return false;
}

// Plugin entry point
int plugin_init(struct plugin_name_args *plugin_info, struct plugin_gcc_version *version) {

	// Version mismatch?
    if (!plugin_default_version_check(version, &gcc_version)) {
        PRINT_ERROR("Version mismatch in plugin_init()\n");
        return 1;
    }

	// Allocate space for user params data struct
	my_callback_params_t *my_params = (my_callback_params_t *) xmalloc(sizeof(my_callback_params_t));
	my_params->keep_files = false;
	my_params->symbols_opt_path = NULL;
	my_params->symbols_canonical_path = NULL;

	bool disabled = false;

	for (int i=0; i < plugin_info->argc; i++)
	{
		const char *key = plugin_info->argv[i].key;
		char *value = plugin_info->argv[i].value; // NULL if given without "=..."

		// -fplugin-arg-optimizer_plugin-disable=1
		if (strcmp(key, "disable") == 0) {
			disabled = parse_bool_arg(key, value);
		}
		// -fplugin-arg-optimizer_plugin-keep-files=1
		else if (strcmp(key, "keep-files") == 0) {
			my_params->keep_files = parse_bool_arg(key, value);
		}
		// -fplugin-arg-optimizer_plugin-symbols-opt-path=<path_to_symbols_opt_file>
		else if (strcmp(key, "symbols-opt-path") == 0) {
			if (value != NULL && value[0] != '\0') {
				my_params->symbols_opt_path = value;
			} else {
				PRINT_WARNING("Argument '%s' needs a path, ignored\n", key);
			}
		}
		// -fplugin-arg-optimizer_plugin-symbols-canonical-path=<path_to_symbols_canonical_file>
		else if (strcmp(key, "symbols-canonical-path") == 0) {
			if (value != NULL && value[0] != '\0') {
				my_params->symbols_canonical_path = value;
			} else {
				PRINT_WARNING("Argument '%s' needs a path, ignored\n", key);
			}
		}
		else {
			PRINT_WARNING("Unknown argument '%s', ignored\n", key);
		}
	}

	// Checked after the loop, so every argument gets validated whatever the order
	if (disabled) {
		free(my_params);
		return 0;
	}

    register_callback(plugin_info->base_name, PLUGIN_FINISH, callback, (void *)my_params);

    return 0;
}