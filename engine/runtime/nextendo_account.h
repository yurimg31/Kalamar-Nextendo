// Experimental 12.0.0 account supplied before any game thread starts.
#ifndef KALAMAR_NEXTENDO_ACCOUNT_H
#define KALAMAR_NEXTENDO_ACCOUNT_H
#include <stdint.h>
int nextendo_read_account(void);
int nextendo_clock_sync(void);
int64_t nextendo_network_time(void);
int account_handle_open(const void *handle);
#endif
