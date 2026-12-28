FROM scratch
COPY --chmod=0555 build/shop /shop
USER 10001:10001
ENTRYPOINT ["/shop"]
