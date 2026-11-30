CC ?= gcc
PYTHON ?= /home/jt0/.cache/holomorphic-edge/solving-miner-venv/bin/python
PROFILE ?= portable
ISA_portable = -march=x86-64 -mtune=skylake
ISA_native = -march=skylake -mno-avx512f -mtune=skylake
CFLAGS = -O3 $(ISA_$(PROFILE)) -std=c11 -Wall -Wextra -Werror -ffp-contract=off -fno-lto -Iinclude
CORE = src/hx1p_types.c src/hx1p_wcnf.c src/hx1p_oryon_cdcl_wmaxsat.c
NUMERIC = src/hx1p_oryon_neon_ir.c
BIN = build/$(PROFILE)
.PHONY: all build-inner check check-inner native-check clean
all:
	$(PYTHON) tools/budget_exec.py --seconds 120 -- $(MAKE) PROFILE=$(PROFILE) build-inner
build-inner: $(BIN)/hhx_wcnf_verify $(BIN)/test_cpu_selftest $(BIN)/test_numeric_selftest $(BIN)/zec_l2g_scanner $(BIN)/hx1p_ast_innovator $(BIN)/solver_runner $(BIN)/runtime_numeric_test $(BIN)/hx1p_exec_guard build/libl2g_ring.so
	$(PYTHON) tools/check_isa.py $(PROFILE)
$(BIN)/hhx_wcnf_verify $(BIN)/test_cpu_selftest $(BIN)/test_numeric_selftest $(BIN)/zec_l2g_scanner $(BIN)/hx1p_ast_innovator $(BIN)/solver_runner $(BIN)/runtime_numeric_test $(BIN)/r21_ref.o: $(wildcard include/*.h) Makefile
$(BIN):
	mkdir -p $@
$(BIN)/hhx_wcnf_verify: src/hx1p_types.c src/hx1p_wcnf.c src/hx1p_wcnf_io_verify.c | $(BIN)
	$(CC) $(CFLAGS) $(filter %.c %.o,$^) -lm -o $@
$(BIN)/test_cpu_selftest: $(CORE) src/hx1p_cpu_selftest.c | $(BIN)
	$(CC) $(CFLAGS) $(filter %.c %.o,$^) -lm -o $@
$(BIN)/test_numeric_selftest: src/hx1p_types.c $(NUMERIC) src/hx1p_numeric_selftest.c | $(BIN)
	$(CC) $(CFLAGS) $(filter %.c %.o,$^) -lm -o $@
$(BIN)/r21_ref.o: src/hx1p_oryon_cdcl_r21_ref.c | $(BIN)
	$(CC) $(CFLAGS) -Dhx1p_soft_index_bytes=r21_soft_index_bytes -Dhx1p_soft_index_build=r21_soft_index_build -Dhx1p_cpu_min_bytes=r21_cpu_min_bytes -Dhx1p_cpu_solve=r21_cpu_solve -Dhx1p_cpu_solve_hooked=r21_cpu_solve_hooked -c src/hx1p_oryon_cdcl_r21_ref.c -o $@
$(BIN)/hx1p_ast_innovator: $(CORE) $(NUMERIC) src/hx1p_ast_innovator.c $(BIN)/r21_ref.o | $(BIN)
	$(CC) $(CFLAGS) $(filter %.c %.o,$^) -lm -o $@
$(BIN)/zec_l2g_scanner: $(CORE) $(NUMERIC) src/zec_l2g_scanner.c | $(BIN)
	$(CC) $(CFLAGS) $(filter %.c %.o,$^) -lm -o $@
$(BIN)/solver_runner: $(CORE) $(NUMERIC) src/solver_runner.c | $(BIN)
	$(CC) $(CFLAGS) $(filter %.c %.o,$^) -lm -o $@
$(BIN)/runtime_numeric_test: src/hx1p_types.c $(NUMERIC) src/runtime_numeric_test.c | $(BIN)
	$(CC) $(CFLAGS) $(filter %.c %.o,$^) -lm -o $@
$(BIN)/hx1p_exec_guard: src/hx1p_exec_guard.c Makefile | $(BIN)
	$(CC) $(CFLAGS) $< -o $@
build/libl2g_ring.so: src/l2g_ring.c
	mkdir -p build
	$(CC) -O3 -march=x86-64 -std=c11 -Wall -Wextra -Werror -fPIC -shared $< -o $@
check:
	$(PYTHON) tools/budget_exec.py --seconds 120 -- $(MAKE) PROFILE=$(PROFILE) check-inner
check-inner: build-inner
	$(BIN)/hhx_wcnf_verify --selftest-gate0
	$(BIN)/test_cpu_selftest
	$(BIN)/test_numeric_selftest
	$(BIN)/runtime_numeric_test
	cd $(BIN) && ./zec_l2g_scanner && ./hx1p_ast_innovator
	$(PYTHON) -m unittest discover -s tests -v
native-check:
	$(MAKE) PROFILE=native check
clean:
	rm -rf build

# Experimental only. Never part of all/check or admitted runtime without qualification.
cuda-offer-object:
	command -v nvcc
	mkdir -p build/experimental-cuda
	nvcc -O3 -arch=sm_61 -Iinclude -c cuda/hx1p_incumbent_host.cu -o build/experimental-cuda/offer.o
