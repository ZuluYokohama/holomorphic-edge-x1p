CC ?= gcc
PYTHON ?= /home/jt0/.cache/holomorphic-edge/solving-miner-venv/bin/python
PROFILE ?= portable
ISA_portable = -march=x86-64 -mtune=skylake
ISA_native = -march=skylake -mno-avx512f -mtune=skylake
CFLAGS = -O3 $(ISA_$(PROFILE)) -std=c11 -Wall -Wextra -Werror -ffp-contract=off -fno-lto -Iinclude
CORE = src/hx1p_types.c src/hx1p_wcnf.c src/hx1p_oryon_cdcl_wmaxsat.c
NUMERIC = src/hx1p_oryon_neon_ir.c
BIN = build/$(PROFILE)
EXECUTABLES = hhx_wcnf_verify test_cpu_selftest test_numeric_selftest zec_l2g_scanner hx1p_ast_innovator solver_runner runtime_numeric_test hx1p_exec_guard test_offer_contract
.PHONY: all build-inner check check-inner native-check clean
all:
	$(PYTHON) tools/budget_exec.py --seconds 120 -- $(MAKE) PROFILE=$(PROFILE) build-inner
build-inner: $(addprefix $(BIN)/,$(EXECUTABLES)) build/libl2g_ring.so
	$(PYTHON) tools/check_isa.py $(PROFILE) $(EXECUTABLES)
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
$(BIN)/test_offer_contract: $(CORE) src/hx1p_offer_contract.c src/test_offer_contract.c $(wildcard include/*.h) Makefile | $(BIN)
	$(CC) $(CFLAGS) $(filter %.c %.o,$^) -lm -o $@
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
	$(BIN)/test_offer_contract
	cd $(BIN) && ./zec_l2g_scanner && ./hx1p_ast_innovator
	$(PYTHON) -m unittest discover -s tests -v
native-check:
	$(MAKE) PROFILE=native check
clean:
	rm -rf build

# Experimental only. Never part of all/check or admitted runtime without qualification.
NVCC ?= nvcc
CUDA_HOST_CXX ?= g++-13
CUDA_C_SOURCES = $(CORE) $(NUMERIC) src/solver_runner.c src/hx1p_offer_contract.c
CUDA_C_OBJECTS = $(patsubst src/%.c,build/experimental-cuda/%.o,$(CUDA_C_SOURCES))
.PHONY: cuda-offer-object cuda-offer-inner
cuda-offer-object:
	$(PYTHON) tools/budget_exec.py --seconds 120 -- $(MAKE) cuda-offer-inner
cuda-offer-inner:
	$(PYTHON) tools/cuda_preflight.py --nvcc $(NVCC) --host-cxx $(CUDA_HOST_CXX)
	mkdir -p build/experimental-cuda
	$(NVCC) -O3 -arch=sm_61 -std=c++17 -ccbin $(CUDA_HOST_CXX) -Xcompiler=-march=x86-64,-mno-avx512f,-Wall,-Wextra,-Werror -Iinclude -c cuda/hx1p_incumbent_host.cu -o build/experimental-cuda/offer.o
	$(MAKE) $(CUDA_C_OBJECTS)
	$(NVCC) -arch=sm_61 -ccbin $(CUDA_HOST_CXX) $(CUDA_C_OBJECTS) build/experimental-cuda/offer.o -lm -o build/experimental-cuda/solver_runner
	$(PYTHON) tools/check_isa.py experimental-cuda solver_runner
build/experimental-cuda/%.o: src/%.c $(wildcard include/*.h) Makefile
	$(CC) -O3 -march=x86-64 -mtune=skylake -std=c11 -Wall -Wextra -Werror -ffp-contract=off -fno-lto -DHX1P_CUDA_OFFER -Iinclude -c $< -o $@

.PHONY: cuda-device-contract cuda-device-inner
cuda-device-contract:
	$(PYTHON) tools/budget_exec.py --seconds 120 -- $(MAKE) cuda-device-inner
cuda-device-inner: cuda-offer-inner
	$(NVCC) -O3 -arch=sm_61 -std=c++17 -ccbin $(CUDA_HOST_CXX) -Xcompiler=-march=x86-64,-mno-avx512f,-Wall,-Wextra,-Werror -DHX1P_GPU_FAULT_TEST -Iinclude -c cuda/hx1p_incumbent_host.cu -o build/experimental-cuda/offer_fault.o
	$(NVCC) -O3 -arch=sm_61 -std=c++17 -ccbin $(CUDA_HOST_CXX) -Xcompiler=-march=x86-64,-mno-avx512f,-Wall,-Wextra,-Werror -DHX1P_GPU_FAULT_TEST -Iinclude cuda/hx1p_device_contract.cu $(filter-out build/experimental-cuda/solver_runner.o,$(CUDA_C_OBJECTS)) build/experimental-cuda/offer_fault.o -lm -o build/experimental-cuda/test_gpu_device
	$(PYTHON) tools/check_isa.py experimental-cuda solver_runner test_gpu_device
