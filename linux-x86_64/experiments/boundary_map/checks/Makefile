include Makefile

.PHONY: check-guidance
check-guidance: build/check_guidance
	$< bm-cpu
	$< bm-gpu

build/check_guidance: checks/guidance.c build/coordinator.c map.h build/map.o $(CORE) $(addprefix $(ROOT)/build/,hx1p_oryon_cdcl_wmaxsat.o hx1p_gate1_swarm.o)
	$(CC) $(CPPFLAGS) $(CFLAGS) -DHX1P_GATE3=1 $< $(filter %.o,$^) -o $@ $(LIBS)
