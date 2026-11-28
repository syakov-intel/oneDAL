    static void xsyrk(const char * uplo)
    {
        __DAAL_MKLFN_CALL_BLAS(
            dsyrk, (uplo));
    }
