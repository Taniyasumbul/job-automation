import Image from "next/image";
import icon from "./icon.png";

export default function Brand() {
  return <div className="brand">
    <Image className="brand-icon" src={icon} width={30} height={30} alt="" unoptimized />
    <span>Job Search</span>
  </div>;
}
