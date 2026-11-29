ROOT := ../..
MAP := ../boundary_map
CC := gcc
CPPFLAGS := -I. -I$(MAP) -I$(ROOT)/include -I$(ROOT)/.deps/ubuntu/usr/include -DHX1P_GATE3=1
CFLAGS := -std=c11 -O2 -Wall -Wextra -Werror -ffp-contract=off
FROZEN := $(addprefix $(ROOT)/build/,hx1p_types.o hx1p_wcnf.o hx1p_x86_avx2_ir.o hx1p_gate1_fp16_schur.o hx1p_gate1_swarm.o hx1p_opencl.o)

all: build/arm_d

build:
	mkdir -p build

build/solver.c build/coordinator.c &: generate.py $(ROOT)/src/hx1p_gate1.c $(ROOT)/src/hx1p_oryon_cdcl_wmaxsat.c | build
	python3 -B generate.py

build/startup.o: startup.c startup.h $(MAP)/map.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@

build/solver.o: build/solver.c startup.h $(MAP)/map.h
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@

build/arm_d: build/coordinator.c build/solver.o build/startup.o $(MAP)/build/map.o $(FROZEN) startup.h
	$(CC) $(CPPFLAGS) $(CFLAGS) $(filter-out %.h,$^) -o $@ -lm -lpthread -l:libOpenCL.so.1
