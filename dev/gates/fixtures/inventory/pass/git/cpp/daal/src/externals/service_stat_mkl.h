    void compute(int id)
    {
        __DAAL_VSLFN_CALL((std::is_same<fpType, double>::value ? vsldSSCompute : vslsSSCompute), (task, id), errcode);
    }
