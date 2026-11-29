ROOT := ../..
CC := gcc
CPPFLAGS := -I. -I$(ROOT)/include -I$(ROOT)/.deps/ubuntu/usr/include -DBM_KERNEL='"$(abspath rational.cl)"'
CFLAGS := -std=c11 -Wall -Wextra -Werror -O2 -ffp-contract=off -mavx2
LIBS := -lpthread -lm -l:libOpenCL.so.1
CORE := $(addprefix $(ROOT)/build/,hx1p_types.o hx1p_opencl.o hx1p_wcnf.o hx1p_x86_avx2_ir.o hx1p_gate1_fp16_schur.o)

all: build/probe build/arm_d

build:
	mkdir -p $@

build/coordinator.c build/legacy.c &: generate.py worker.inc $(ROOT)/src/hx1p_gate1.c | build
	python3 -B generate.py

build/map.o: map.c map.h rational.cl | build
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@

build/probe: probe.c map.h build/legacy.c build/map.o $(CORE)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(filter-out %.h,$^) -o $@ $(LIBS)

build/arm_d: build/coordinator.c map.h build/map.o $(CORE) $(addprefix $(ROOT)/build/,hx1p_oryon_cdcl_wmaxsat.o hx1p_gate1_swarm.o)
	$(CC) $(CPPFLAGS) $(CFLAGS) -DHX1P_GATE3=1 $(filter-out %.h,$^) -o $@ $(LIBS)
