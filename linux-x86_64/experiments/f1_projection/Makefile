ROOT := ../..
CC := gcc
CFLAGS := -std=c11 -Wall -Wextra -Werror -O2 -ffp-contract=off -I$(ROOT)/include -I$(ROOT)/.deps/ubuntu/usr/include
COMMON := $(ROOT)/src/hx1p_types.c $(ROOT)/src/hx1p_wcnf.c
WORKER := worker.c $(COMMON) $(ROOT)/src/hx1p_oryon_cdcl_wmaxsat.c $(ROOT)/src/hx1p_gate1_swarm.c $(ROOT)/src/hx1p_opencl.c $(ROOT)/src/hx1p_x86_avx2_ir.c
HEADERS := $(wildcard $(ROOT)/include/*.h)
all: .build/worker .build/hhx_wcnf_verify
.build:
	mkdir -p $@
.build/worker: $(WORKER) $(HEADERS) | .build
	$(CC) $(CFLAGS) -mavx2 $(WORKER) -o $@ -lm -lpthread -ldl -l:libOpenCL.so.1
.build/hhx_wcnf_verify: $(COMMON) $(ROOT)/src/hx1p_wcnf_io_verify.c $(HEADERS) | .build
	$(CC) $(CFLAGS) $(COMMON) $(ROOT)/src/hx1p_wcnf_io_verify.c -o $@ -lm
